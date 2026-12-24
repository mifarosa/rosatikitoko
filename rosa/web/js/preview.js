// Live 9:16 preview: the video is framed on a canvas, captions come from the renderer's own script.
import { effect, html, useEffect, useRef } from '/vendor/preact.js';
import { clamp } from './format.js';
import { HEIGHT, WIDTH, regions } from './framing.js';
import { put } from './edits.js';
import { app } from './state.js';
import { SubtitleLayer } from './subtitles.js';

const tiny = [[18, 32], [54, 96]].map(([w, h]) => Object.assign(document.createElement('canvas'), { width: w, height: h }));

/** Blurred backdrop without ctx.filter, which Safari lacks: shrink, then enlarge smoothly in two steps. */
function backdrop(ctx, video) {
  const vw = video.videoWidth, vh = video.videoHeight, w = Math.min(vw, (vh * 9) / 16), h = Math.min(vh, (vw * 16) / 9);
  let from = video, box = [(vw - w) / 2, (vh - h) / 2, w, h];
  for (const step of tiny) {
    const c = step.getContext('2d');
    c.imageSmoothingQuality = 'high';
    c.drawImage(from, ...box, 0, 0, step.width, step.height);
    from = step;
    box = [0, 0, step.width, step.height];
  }
  ctx.drawImage(from, ...box, 0, 0, WIDTH, HEIGHT);
  ctx.fillStyle = 'rgba(0,0,0,.2)';
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
}

export function drawFrame(ctx, video, edit, faces, t) {
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  if (!video.videoWidth) return;
  if (edit.layout.mode === 'fit' && edit.layout.fit.bg === 'blur') backdrop(ctx, video);
  for (const { src, dst } of regions(edit.layout, faces, video.videoWidth, video.videoHeight, t)) {
    ctx.drawImage(video, src.x, src.y, src.w, src.h, dst.x, dst.y, dst.w, dst.h);
  }
}

/** Call fn(time) for every new video frame, also after seeking while paused. */
export function onFrames(video, fn) {
  let alive = true;
  if (video.requestVideoFrameCallback) {
    const next = (_, info) => { if (!alive) return; fn(info.mediaTime); video.requestVideoFrameCallback(next); };
    video.requestVideoFrameCallback(next);
  } else {
    const loop = () => { if (!alive) return; if (!video.paused) fn(video.currentTime); requestAnimationFrame(loop); };
    loop();
  }
  const still = () => fn(video.currentTime);
  video.addEventListener('seeked', still);
  video.addEventListener('loadeddata', still);
  return () => { alive = false; video.removeEventListener('seeked', still); video.removeEventListener('loadeddata', still); };
}

/** Move the picture inside its crop by a distance given in canvas pixels. */
export function panLayout(layout, region, dx, dy, sw, sh) {
  const k = region.src.w / region.dst.w, moveX = -dx * k, moveY = -dy * k;
  const slide = (value, free, by) => (free > 1 ? clamp(value + by / free, 0, 1) : value);
  if (region.id === 'cam') {
    const cam = layout.split.cam;
    return put(layout, ['split', 'cam'], { ...cam, x: clamp((region.src.x + moveX) / sw, 0, 1 - region.src.w / sw), y: clamp((region.src.y + moveY) / sh, 0, 1 - region.src.h / sh) });
  }
  if (region.id === 'fit') return layout;
  const path = region.id === 'game' ? ['split', 'game'] : ['fill'], spec = region.id === 'game' ? layout.split.game : layout.fill;
  let x = layout.mode === 'track' ? spec.x : slide(spec.x, sw - region.src.w, moveX);
  if (Math.abs(x - 0.5) < 0.012 && Math.abs(moveX) < 6) x = 0.5; // Settle in the middle.
  return put(layout, path, { ...spec, x, y: slide(spec.y, sh - region.src.h, moveY) });
}

export function zoomLayout(layout, id, factor) {
  if (id === 'cam') return put(layout, ['split', 'cam', 'w'], clamp(layout.split.cam.w / factor, 0.05, 1));
  const path = { game: ['split', 'game', 'zoom'], fit: ['fit', 'zoom'], fill: ['fill', 'zoom'] }[id];
  const now = path.reduce((o, key) => o[key], layout);
  return put(layout, path, clamp(now * factor, 1, 4));
}

const TEXTS = [['captions', 0.055], ['title', 0.045], ['handle', 0.03]];

export function Preview({ editor, player, children }) {
  const frame = useRef();
  useEffect(() => {
    if (!player) return;
    const box = frame.current, { video } = player;
    const picture = Object.assign(document.createElement('canvas'), { className: 'layer' });
    const letters = Object.assign(document.createElement('canvas'), { className: 'layer' });
    box.prepend(picture, letters);
    const ctx = picture.getContext('2d', { alpha: false });
    const subs = new SubtitleLayer(letters, app.value.fonts);
    let time = video.currentTime;

    const paint = () => {
      if (!picture.width) return;
      ctx.setTransform(picture.width / WIDTH, 0, 0, picture.height / HEIGHT, 0, 0);
      drawFrame(ctx, video, editor.edit.value, editor.clip.value.faces, time);
    };
    const size = new ResizeObserver(() => {
      const { width } = box.getBoundingClientRect(), wide = Math.min(WIDTH, Math.round(width * Math.min(devicePixelRatio || 1, 2)));
      if (!wide) return;
      picture.width = wide;
      picture.height = Math.round((wide * HEIGHT) / WIDTH);
      ctx.imageSmoothingQuality = 'high';
      paint();
    });
    size.observe(box);
    const stopFrames = onFrames(video, (t) => { time = t; paint(); subs.paint(t); });
    const stopEdits = effect(() => { editor.edit.value; editor.clip.value.faces; paint(); });
    const stopScript = effect(() => { if (editor.script.value) subs.load(editor.script.value); });
    const stopHands = hands(box, editor, video, () => time);
    return () => {
      stopFrames(); stopEdits(); stopScript(); stopHands(); size.disconnect(); subs.close(); picture.remove(); letters.remove();
    };
  }, [editor, player]);
  return html`<div class="phone-frame" ref=${frame}>${children}</div>`;
}

/** Dragging: texts move up and down, anything else moves the picture. Wheel and pinch zoom. */
function hands(box, editor, video, now) {
  const stop = new AbortController(), pointers = new Map();
  let drag = null, pinch = null;
  const place = (e) => { const r = box.getBoundingClientRect(); return { x: ((e.clientX - r.left) / r.width) * WIDTH, y: ((e.clientY - r.top) / r.height) * HEIGHT }; };
  const regionAt = ({ x, y }) => regions(editor.edit.value.layout, editor.clip.value.faces, video.videoWidth, video.videoHeight, now())
    .findLast((r) => x >= r.dst.x && x <= r.dst.x + r.dst.w && y >= r.dst.y && y <= r.dst.y + r.dst.h);
  const textAt = ({ y }) => {
    const edit = editor.edit.value;
    const shown = TEXTS.filter(([key]) => edit[key].on && (key !== 'captions' || editor.words.value.length) && (key === 'captions' || edit[key].text));
    return shown.map(([key, reach]) => [key, Math.abs(edit[key].y - y / HEIGHT), reach]).filter(([, gap, reach]) => gap < reach).sort((a, b) => a[1] - b[1])[0]?.[0];
  };
  const on = (kind, fn, more) => box.addEventListener(kind, fn, { signal: stop.signal, ...more });

  on('pointerdown', (e) => {
    if (e.button || !video.videoWidth) return;
    box.setPointerCapture(e.pointerId);
    const p = place(e);
    pointers.set(e.pointerId, p);
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { gap: Math.hypot(a.x - b.x, a.y - b.y), id: (regionAt(a) || { id: 'fill' }).id };
      drag = null;
      return;
    }
    const text = textAt(p);
    drag = text ? { text, from: p, y: editor.edit.value[text].y } : { region: regionAt(p), last: p };
    drag.start = p;
  });
  on('pointermove', (e) => {
    const p = place(e);
    if (!pointers.has(e.pointerId)) { box.dataset.over = textAt(p) || 'picture'; return; }
    pointers.set(e.pointerId, p);
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()], gap = Math.hypot(a.x - b.x, a.y - b.y);
      editor.put(['layout'], zoomLayout(editor.edit.value.layout, pinch.id, gap / Math.max(pinch.gap, 1)), 'zoom');
      pinch.gap = gap;
      return;
    }
    if (!drag || (!drag.moved && Math.hypot(p.x - drag.start.x, p.y - drag.start.y) < 14)) return;
    drag.moved = true;
    box.dataset.dragging = drag.text ? 'text' : 'picture';
    if (drag.text) editor.put([drag.text, 'y'], Math.round(clamp(drag.y + (p.y - drag.from.y) / HEIGHT, 0.04, 0.96) * 1000) / 1000);
    else if (drag.region) {
      // Work from the current crop, so the picture stays under the finger.
      const region = regions(editor.edit.value.layout, editor.clip.value.faces, video.videoWidth, video.videoHeight, now()).find((r) => r.id === drag.region.id);
      if (region) editor.put(['layout'], panLayout(editor.edit.value.layout, region, p.x - drag.last.x, p.y - drag.last.y, video.videoWidth, video.videoHeight), 'pan');
      drag.last = p;
    }
  });
  const end = (e) => {
    const was = drag;
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    drag = null;
    delete box.dataset.dragging;
    editor.seal();
    if (e.type === 'pointerup' && was && !was.moved) box.dispatchEvent(new CustomEvent('press'));
  };
  on('pointerup', end);
  on('pointercancel', end);
  on('wheel', (e) => {
    e.preventDefault();
    const region = regionAt(place(e));
    if (region) editor.put(['layout'], zoomLayout(editor.edit.value.layout, region.id, Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015))), 'zoom');
  }, { passive: false });
  return () => stop.abort();
}

/** What TikTok draws over a video, so nothing important ends up underneath. */
export const TikTokOverlay = () => html`<svg class="layer overlay" viewBox="0 0 1080 1920" aria-hidden="true">
  <g fill="#fff" fill-opacity=".85" stroke="#000" stroke-opacity=".35" stroke-width="2">
    <rect x="330" y="96" width="170" height="26" rx="13" /><rect x="560" y="96" width="190" height="26" rx="13" />
    <circle cx="990" cy="900" r="50" />
    <path d="M990 1092c-26-46-74-24-60 16 9 26 60 58 60 58s51-32 60-58c14-40-34-62-60-16z" />
    <path d="M944 1230h92a22 22 0 0 1 22 22v44a22 22 0 0 1-22 22h-30l-34 28v-28h-28a22 22 0 0 1-22-22v-44a22 22 0 0 1 22-22z" />
    <path d="M958 1386h64a10 10 0 0 1 10 10v94l-42-30-42 30v-94a10 10 0 0 1 10-10z" />
    <path d="M1000 1540l56 46-56 46v-28c-34 0-56 8-72 30 4-42 28-68 72-68z" />
    <circle cx="990" cy="1738" r="42" />
    <rect x="44" y="1590" width="300" height="32" rx="16" /><rect x="44" y="1650" width="690" height="26" rx="13" />
    <rect x="44" y="1696" width="520" height="26" rx="13" /><rect x="44" y="1750" width="380" height="24" rx="12" />
  </g></svg>`;
