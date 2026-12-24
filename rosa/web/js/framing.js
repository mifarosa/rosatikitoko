// Mirror of rosa/media/framing.py for the live preview. Change both together.
import { clamp } from './format.js';

export const WIDTH = 1080, HEIGHT = 1920;

/** Largest crop with the cell's aspect ratio; x and y slide it across the leftover space. */
export function cover(srcW, srcH, cellW, cellH, x, y, zoom) {
  const aspect = cellW / cellH;
  let w = srcW, h = srcW / aspect;
  if (srcW / srcH > aspect) { w = srcH * aspect; h = srcH; }
  zoom = clamp(zoom, 1, 4);
  w /= zoom; h /= zoom;
  return { x: (srcW - w) * clamp(x, 0, 1), y: (srcH - h) * clamp(y, 0, 1), w, h };
}

/** Heights of the camera and game cells. */
export function splitCells(ratio) {
  const cam = Math.floor(HEIGHT * clamp(ratio, 0.2, 0.7) / 2) * 2;
  return [cam, HEIGHT - cam];
}

export function camRect(srcW, srcH, cam, cellH) {
  const aspect = WIDTH / cellH;
  let w = clamp(cam.w, 0.05, 1) * srcW, h = w / aspect;
  if (h > srcH) { w = srcH * aspect; h = srcH; }
  return { x: clamp(cam.x * srcW, 0, srcW - w), y: clamp(cam.y * srcH, 0, srcH - h), w, h };
}

/** Size of the foreground in fit mode. */
export function fitSize(srcW, srcH, zoom) {
  const base = Math.min(WIDTH / srcW, HEIGHT / srcH);
  const scale = Math.min(base * clamp(zoom, 1, 4), Math.max(WIDTH / srcW, HEIGHT / srcH));
  return { w: srcW * scale, h: srcH * scale };
}

/** Face centre (0..1 of source width) at time t, eased between keyframes. */
export function trackX(path, t) {
  if (!path.length) return 0.5;
  if (t <= path[0].t) return path[0].x;
  for (let i = 0; i + 1 < path.length; i++) {
    const a = path[i], b = path[i + 1];
    if (a.t <= t && t < b.t) {
      let k = (t - a.t) / (b.t - a.t);
      k = k * k * (3 - 2 * k);
      return a.x + (b.x - a.x) * k;
    }
  }
  return path[path.length - 1].x;
}

/** Source rectangles in use at time t, each with the canvas area it fills. */
export function regions(layout, faces, srcW, srcH, t) {
  const { mode } = layout;
  if (mode === 'split') {
    const s = layout.split, [camH, gameH] = splitCells(s.ratio);
    const camY = s.cam_first ? 0 : gameH, gameY = s.cam_first ? camH : 0;
    return [
      { id: 'game', src: cover(srcW, srcH, WIDTH, gameH, s.game.x, s.game.y, s.game.zoom), dst: { x: 0, y: gameY, w: WIDTH, h: gameH } },
      { id: 'cam', src: camRect(srcW, srcH, s.cam, camH), dst: { x: 0, y: camY, w: WIDTH, h: camH } },
    ];
  }
  if (mode === 'fit') {
    const { w, h } = fitSize(srcW, srcH, layout.fit.zoom);
    const shownW = Math.min(w, WIDTH), shownH = Math.min(h, HEIGHT), scale = w / srcW;
    return [{
      id: 'fit',
      src: { x: (srcW - shownW / scale) / 2, y: (srcH - shownH / scale) / 2, w: shownW / scale, h: shownH / scale },
      dst: { x: (WIDTH - shownW) / 2, y: (HEIGHT - shownH) / 2, w: shownW, h: shownH },
    }];
  }
  const f = layout.fill, src = cover(srcW, srcH, WIDTH, HEIGHT, f.x, f.y, f.zoom);
  if (mode === 'track' && faces.length) src.x = clamp(trackX(faces, t) * srcW - src.w / 2, 0, srcW - src.w);
  return [{ id: 'fill', src, dst: { x: 0, y: 0, w: WIDTH, h: HEIGHT } }];
}
