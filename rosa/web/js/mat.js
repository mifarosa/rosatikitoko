// The cutting mat: zoomable timelines for whole videos and for a single clip.
import { clamp, clock } from './format.js';

export const COLOURS = {
  mat: '#f2a7b9', line: '#f6bfcc', strong: '#ffe3ea', ink: '#000000', faded: '#c4768c', rosa: '#d6225b', blade: '#ffd21f', paper: '#ffffff',
};
// Seconds per labelled line, and how many squares it is divided into.
const STEPS = [[0.1, 2], [0.2, 2], [0.5, 5], [1, 5], [2, 4], [5, 5], [10, 5], [15, 3], [30, 3], [60, 6], [120, 4], [300, 5], [600, 5],
  [900, 3], [1800, 3], [3600, 6], [7200, 4]];
const RULER = 24;
const BLADE = 13;

/** Loudness with a max pyramid, so drawing costs the same at every zoom level. */
export class Levels {
  constructor(bytes, rate, partial = false) {
    this.rate = rate;
    this.partial = partial; // Long broadcasts are only sampled at first.
    this.rows = [bytes];
    while (this.rows.at(-1).length > 512) {
      const from = this.rows.at(-1), to = new Uint8Array(Math.ceil(from.length / 4));
      for (let i = 0; i < from.length; i++) if (from[i] > to[i >> 2]) to[i >> 2] = from[i];
      this.rows.push(to);
    }
  }

  static decode({ rate, data, partial }) {
    return new Levels(Uint8Array.from(atob(data), (c) => c.charCodeAt(0)), rate, partial);
  }

  /** The same loudness with one stretch replaced by a closer look. */
  patch({ start, data }) {
    const bytes = this.rows[0].slice(), better = Uint8Array.from(atob(data), (c) => c.charCodeAt(0)), at = Math.round(start * this.rate);
    bytes.set(better.subarray(0, bytes.length - at), at);
    return new Levels(bytes, this.rate, this.partial);
  }

  get empty() { return !this.rows[0].length; }

  /** Loudest value (0..1) between two times. */
  peak(a, b) {
    const span = Math.max(1, (b - a) * this.rate);
    const k = clamp(Math.floor(Math.log(span) / Math.log(4)), 0, this.rows.length - 1), size = 4 ** k, row = this.rows[k];
    let top = 0;
    const from = Math.max(0, Math.floor((a * this.rate) / size)), to = Math.min(row.length, Math.max(from + 1, Math.ceil((b * this.rate) / size)));
    for (let i = from; i < to; i++) if (row[i] > top) top = row[i];
    return top / 255;
  }
}

/** Base view: mat, ruler, zooming, panning and pointer routing. Subclasses draw the content. */
export class Mat {
  constructor(canvas, duration) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.duration = duration;
    this.start = 0;
    this.scale = 0; // Pixels per second.
    this.width = this.height = 0;
    this.pointers = new Map();
    this.drag = null;
    this.hover = null;
    this.watchers = []; // Called whenever another part comes into view.
    this.stop = new AbortController();
    const on = (kind, fn, more = {}) => canvas.addEventListener(kind, fn, { signal: this.stop.signal, ...more });
    on('wheel', (e) => this.wheel(e), { passive: false });
    on('pointerdown', (e) => this.down(e));
    on('pointermove', (e) => this.move(e));
    on('pointerup', (e) => this.up(e));
    on('pointercancel', (e) => this.up(e));
    on('pointerleave', () => { if (!this.drag) { this.hover = null; this.redraw(); } });
    this.observer = new ResizeObserver(() => this.measure());
    this.observer.observe(canvas);
    document.fonts.ready.then(() => this.redraw());
  }

  close() { this.closed = true; this.stop.abort(); this.observer.disconnect(); }

  measure() {
    const box = this.canvas.getBoundingClientRect(), ratio = Math.min(devicePixelRatio || 1, 3);
    if (!box.width || !box.height) return;
    const before = this.width, whole = before && this.scale <= this.widest * 1.001;
    this.width = box.width;
    this.height = box.height;
    this.canvas.width = Math.round(box.width * ratio);
    this.canvas.height = Math.round(box.height * ratio);
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    if (!this.scale) this.home();
    else if (whole) this.home();
    else if (before) this.look(this.start);
    this.redraw(true);
  }

  /** Bare mat on both sides, so blades at the very start or end can still be grabbed. */
  get margin() { return BLADE + 9; }
  /** The zoom that shows everything. */
  get widest() { return Math.max(1, this.width - this.margin * 2) / Math.max(this.duration, 0.1); }
  get closest() { return 400; }
  home() { this.look(-1, this.widest); }

  look(start, scale = this.scale) {
    this.scale = clamp(scale, this.widest, Math.max(this.widest, this.closest));
    const air = this.margin / this.scale;
    this.start = clamp(start, -air, Math.max(-air, this.duration + air - this.width / this.scale));
    this.redraw();
    for (const fn of this.watchers) fn();
  }

  /** Show a range with some air around it. */
  frame(a, b, air = 0.25) {
    if (!this.width) { this.home = () => { delete this.home; this.frame(a, b, air); }; return; }
    const span = Math.max(b - a, 1) * (1 + air * 2);
    this.look(a - (span - (b - a)) / 2, this.width / span);
  }

  /** Keep the playhead on screen during playback. */
  follow(t) {
    if (this.drag || !this.width) return;
    const x = this.x(t);
    if (x > this.width - 4 || x < 0) this.look(t - (this.width / this.scale) * 0.1);
  }

  x(t) { return (t - this.start) * this.scale; }
  t(x) { return this.start + x / this.scale; }
  zoom(factor, at = this.width / 2) {
    const t = this.t(at), scale = clamp(this.scale * factor, this.widest, Math.max(this.widest, this.closest));
    this.look(t - at / scale, scale);
  }

  wheel(e) {
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : 1, x = e.clientX - this.canvas.getBoundingClientRect().left;
    if (e.ctrlKey || e.metaKey || e.altKey) { this.zoom(Math.exp(-e.deltaY * unit * (e.ctrlKey && !Number.isInteger(e.deltaY) ? 0.012 : 0.003)), x); return; }
    const by = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    this.look(this.start + (by * unit) / this.scale);
  }

  spot(e) {
    const box = this.canvas.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top, touch: e.pointerType === 'touch', shift: e.shiftKey };
  }

  down(e) {
    if (e.button) return;
    this.canvas.setPointerCapture(e.pointerId);
    const p = this.spot(e);
    this.pointers.set(e.pointerId, p);
    if (this.pointers.size === 2) {
      this.drag?.cancel?.();
      const [a, b] = [...this.pointers.values()];
      this.drag = { pinch: true, gap: Math.max(20, Math.abs(a.x - b.x)), scale: this.scale, t: this.t((a.x + b.x) / 2) };
      return;
    }
    this.drag = this.grab(p) || null;
    if (this.drag) this.drag.from = p;
    this.redraw();
  }

  move(e) {
    const p = this.spot(e);
    if (!this.pointers.has(e.pointerId)) {
      this.hover = p;
      this.canvas.style.cursor = this.cursor(p);
      this.redraw();
      return;
    }
    this.pointers.set(e.pointerId, p);
    if (!this.drag) return;
    if (this.drag.pinch) {
      if (this.pointers.size < 2) return;
      const [a, b] = [...this.pointers.values()], middle = (a.x + b.x) / 2;
      const scale = clamp((this.drag.scale * Math.max(20, Math.abs(a.x - b.x))) / this.drag.gap, this.widest, Math.max(this.widest, this.closest));
      this.look(this.drag.t - middle / scale, scale);
      return;
    }
    // Small tremors of a click are not a drag.
    if (!this.drag.moved && Math.hypot(p.x - this.drag.from.x, p.y - this.drag.from.y) < (p.touch ? 8 : 4)) return;
    this.drag.moved = true;
    this.drag.move?.(this.t(p.x), p);
    this.redraw();
  }

  up(e) {
    const p = this.pointers.get(e.pointerId);
    this.pointers.delete(e.pointerId);
    if (!p || !this.drag) return;
    const drag = this.drag;
    if (drag.pinch && this.pointers.size) { this.pointers.clear(); }
    this.drag = null;
    if (!drag.pinch) {
      if (drag.moved) drag.end?.(); else if (e.type === 'pointerup') drag.tap?.(this.t(p.x), p);
    }
    this.redraw();
  }

  /** Dragging with a finger moves the mat itself. */
  panning(extra) {
    const start = this.start;
    const drag = { ...extra, move: (_, p) => this.look(start - (p.x - drag.from.x) / this.scale) };
    return drag;
  }

  grab() { return null; }
  cursor() { return 'default'; }

  redraw(now = false) {
    if (this.closed) return;
    if (now) { this.paint(); return; }
    if (this.queued) return;
    this.queued = true;
    requestAnimationFrame(() => { this.queued = false; if (!this.closed) this.paint(); });
  }

  paint() {
    if (!this.width || !this.scale) return;
    this.surface();
    this.content();
  }

  /** The mat with its printed squares. Every square is a round amount of time. */
  surface() {
    const { ctx, width, height } = this;
    const [step, parts] = STEPS.find(([s]) => s * this.scale >= 76) || STEPS.at(-1);
    const cell = (step / parts) * this.scale;
    ctx.fillStyle = COLOURS.mat;
    ctx.fillRect(0, 0, width, height);
    ctx.lineWidth = 1;
    ctx.strokeStyle = COLOURS.line;
    ctx.beginPath();
    const first = Math.floor(this.start / (step / parts));
    for (let i = first; ; i++) {
      const x = Math.round(this.x((i * step) / parts)) + 0.5;
      if (x > width) break;
      ctx.moveTo(x, RULER); ctx.lineTo(x, height);
    }
    const gap = clamp(cell, 12, 28);
    for (let y = RULER + gap; y < height; y += gap) { ctx.moveTo(0, Math.round(y) + 0.5); ctx.lineTo(width, Math.round(y) + 0.5); }
    ctx.stroke();
    ctx.strokeStyle = COLOURS.strong;
    ctx.fillStyle = COLOURS.ink;
    ctx.font = '900 15px "Sofia Sans Extra Condensed", "Sofia Sans", sans-serif';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.beginPath();
    for (let i = Math.floor(this.start / step); ; i++) {
      const x = Math.round(this.x(i * step)) + 0.5;
      if (x > width) break;
      ctx.moveTo(x, 0); ctx.lineTo(x, height);
      if (i >= 0 && i * step <= this.duration) ctx.fillText(clock(i * step, step < 1), x + 5, RULER / 2 + 1);
    }
    ctx.moveTo(0, RULER + 0.5); ctx.lineTo(width, RULER + 0.5);
    ctx.stroke();
  }

  content() {}

  /** Loudness bars mirrored around a centre line. `tint(t)` picks the colour. */
  bars(levels, top, bottom, tint) {
    if (!levels || levels.empty) return;
    const { ctx } = this, middle = (top + bottom) / 2, reach = (bottom - top) / 2, pitch = 3;
    // Bars are tied to time, so they do not shimmer while the mat moves.
    const step = pitch / this.scale;
    for (let i = Math.floor(this.start / step); ; i++) {
      const t = i * step, x = this.x(t);
      if (x > this.width || t > this.duration) break;
      const colour = t >= 0 && tint(t + step / 2);
      if (!colour) continue;
      const h = Math.max(1, levels.peak(t, t + step) * reach);
      ctx.fillStyle = colour;
      ctx.fillRect(x, middle - h, 2, h * 2);
    }
  }

  /** A cutter blade. side -1 sits left of its time (start), 1 sits right (end). */
  blade(t, side, active) {
    const { ctx, height } = this, x = Math.round(this.x(t)), left = side < 0 ? x - BLADE : x;
    if (x < -BLADE || x > this.width + BLADE) return;
    ctx.fillStyle = COLOURS.blade;
    ctx.strokeStyle = COLOURS.ink;
    ctx.lineWidth = active ? 2.5 : 1.5;
    ctx.beginPath();
    const r = 5, top = RULER - 8, bottom = height - 4;
    if (side < 0) {
      ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.lineTo(left + r, bottom); ctx.arcTo(left, bottom, left, bottom - r, r);
      ctx.lineTo(left, top + r); ctx.arcTo(left, top, left + r, top, r);
    } else {
      ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.lineTo(x + BLADE - r, bottom); ctx.arcTo(x + BLADE, bottom, x + BLADE, bottom - r, r);
      ctx.lineTo(x + BLADE, top + r); ctx.arcTo(x + BLADE, top, x + BLADE - r, top, r);
    }
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.fillStyle = COLOURS.ink;
    const cx = left + BLADE / 2, cy = (top + bottom) / 2;
    for (const dx of [-2.5, 1]) ctx.fillRect(cx + dx, cy - 9, 1.5, 18);
  }

  playhead(t) {
    const { ctx } = this, x = this.x(t);
    if (x < -6 || x > this.width + 6) return;
    ctx.fillStyle = COLOURS.ink;
    ctx.fillRect(Math.round(x) - 1, RULER - 4, 2, this.height - RULER + 4);
    ctx.beginPath();
    ctx.moveTo(x - 6, RULER - 13); ctx.lineTo(x + 6, RULER - 13); ctx.lineTo(x + 6, RULER - 7); ctx.lineTo(x, RULER); ctx.lineTo(x - 6, RULER - 7);
    ctx.closePath(); ctx.fill();
  }

  /** Which blade is under the pointer: 'in', 'out' or null. */
  bladeAt(p, a, b) {
    const slack = p.touch ? 18 : 5, xa = this.x(a), xb = this.x(b);
    const onIn = p.x > xa - BLADE - slack && p.x < xa + slack, onOut = p.x > xb - slack && p.x < xb + BLADE + slack;
    if (onIn && onOut) return Math.abs(p.x - xa) < Math.abs(p.x - xb) ? 'in' : 'out';
    return onIn ? 'in' : onOut ? 'out' : null;
  }
}

/** Whole source video. model(): { a, b, time, levels, heat, moments, clips } ; on: { seek, mark, done } */
export class VideoMat extends Mat {
  constructor(canvas, duration, model, on) {
    super(canvas, duration);
    this.model = model;
    this.on = on;
  }

  get closest() { return 60; }

  grab(p) {
    const { a, b } = this.model();
    const blade = p.y > RULER - 10 && this.bladeAt(p, a, b);
    if (blade) return { blade, move: (t) => this.on.mark(blade, t), end: () => this.on.done?.(blade) };
    if (p.y <= RULER) return { move: (t) => this.on.seek(t), tap: (t) => this.on.seek(t) };
    if (p.touch) return this.panning({ tap: (t) => this.on.seek(t) });
    const origin = this.t(p.x);
    return { move: (t) => this.on.range(Math.min(origin, t), Math.max(origin, t)), end: () => this.on.done?.('range'), tap: (t) => this.on.seek(t) };
  }

  cursor(p) {
    const { a, b } = this.model();
    return p.y > RULER - 10 && this.bladeAt(p, a, b) ? 'ew-resize' : p.y <= RULER ? 'col-resize' : 'text';
  }

  content() {
    const { ctx, height } = this, { a, b, time, levels, heat, clips } = this.model();
    const xa = this.x(a), xb = this.x(b), floor = height - 8, top = RULER + 8;
    // Earlier clips lie on the mat as strips of paper.
    ctx.fillStyle = 'rgba(255,255,255,.5)';
    for (const c of clips) ctx.fillRect(this.x(c.start), height - 8, Math.max(2, (c.end - c.start) * this.scale), 5);
    ctx.fillStyle = COLOURS.paper;
    ctx.fillRect(xa, RULER + 1, Math.max(1, xb - xa), height - RULER - 5);
    if (heat?.length) {
      const step = this.duration / heat.length;
      ctx.fillStyle = 'rgba(214,34,91,.22)';
      ctx.beginPath();
      ctx.moveTo(this.x(0), floor);
      heat.forEach((v, i) => ctx.lineTo(this.x((i + 0.5) * step), floor - v * (floor - top)));
      ctx.lineTo(this.x(this.duration), floor);
      ctx.fill();
    }
    this.bars(levels, top, floor, (t) => (t >= a && t <= b ? COLOURS.rosa : COLOURS.ink));
    const active = this.drag?.blade || (this.hover && this.bladeAt(this.hover, a, b));
    this.blade(a, -1, active === 'in');
    this.blade(b, 1, active === 'out');
    this.playhead(time);
  }
}

/** Thin strip with the whole video and a window showing what the big mat displays. */
export class Overview extends Mat {
  constructor(canvas, duration, main, model, on) {
    super(canvas, duration);
    this.main = main;
    this.model = model;
    this.on = on;
    main.watchers.push(() => this.redraw());
  }

  wheel(e) { this.main.wheel(e); }
  grab(p) {
    const jump = (t) => { this.on.seek(t); this.main.look(t - this.main.width / this.main.scale / 2); };
    jump(this.t(p.x));
    return { move: jump };
  }
  cursor() { return 'pointer'; }
  get margin() { return 0; }
  measure() { super.measure(); if (this.width) { this.start = 0; this.scale = this.widest; this.redraw(true); } }

  surface() {
    const { ctx, width, height } = this;
    ctx.fillStyle = COLOURS.mat;
    ctx.fillRect(0, 0, width, height);
  }

  content() {
    const { ctx, height, width } = this, { a, b, time, levels, heat, moments, clips } = this.model();
    if (heat?.length) {
      ctx.fillStyle = 'rgba(214,34,91,.35)';
      ctx.beginPath(); ctx.moveTo(0, height);
      heat.forEach((v, i) => ctx.lineTo(((i + 0.5) / heat.length) * width, height - v * height * 0.9));
      ctx.lineTo(width, height); ctx.fill();
    }
    // The window: what the big mat shows. The chosen part lies in it as paper, like on the big mat.
    const from = clamp(this.x(this.main.start), 0, width - 6), to = clamp(this.x(this.main.start + this.main.width / this.main.scale), from + 6, width);
    ctx.fillStyle = 'rgba(255,255,255,.3)';
    ctx.fillRect(from, 0, to - from, height);
    ctx.fillStyle = COLOURS.paper;
    ctx.fillRect(this.x(a), 0, Math.max(2, (b - a) * this.scale), height);
    this.bars(levels, 7, height - 7, (t) => (t >= a && t <= b ? COLOURS.rosa : 'rgba(0,0,0,.6)'));
    ctx.fillStyle = COLOURS.blade;
    for (const m of moments) ctx.fillRect(this.x(m.s), 0, Math.max(4, (m.e - m.s) * this.scale), 5);
    ctx.fillStyle = COLOURS.ink;
    for (const c of clips) ctx.fillRect(this.x(c.start), height - 4, Math.max(4, (c.end - c.start) * this.scale), 4);
    ctx.strokeStyle = COLOURS.ink; ctx.lineWidth = 2;
    ctx.strokeRect(from + 1, 1, to - from - 2, height - 2);
    ctx.fillStyle = COLOURS.ink;
    ctx.fillRect(Math.round(this.x(time)) - 1, 0, 2, height);
  }
}

/** One clip with its words. model(): { edit, words, rows, levels, time, range, picked, flagged } ; on: { seek, mark, select, words, done } */
export class ClipMat extends Mat {
  constructor(canvas, duration, model, on) {
    super(canvas, duration);
    this.model = model;
    this.on = on;
  }

  get lanes() {
    const slips = this.height > 130 ? 32 : 26;
    return { slipTop: RULER + 7, slipBottom: RULER + 7 + slips, waveTop: RULER + slips + 14, waveBottom: this.height - 8 };
  }

  /** The slip under a time: one word up close, a whole caption from further away. */
  slipAt(t) {
    const { words, rows } = this.model();
    if (this.scale > 95) { const w = words.find((x) => t >= x.s && t <= x.e); return w && [w]; }
    return rows.find((r) => t >= r.s && t <= r.words.at(-1).e)?.words;
  }

  grab(p) {
    const { edit } = this.model(), { slipTop, slipBottom } = this.lanes;
    const blade = p.y > RULER - 10 && this.bladeAt(p, edit.in, edit.out);
    if (blade) return { blade, move: (t) => this.on.mark(blade, t), end: () => this.on.done?.(blade) };
    if (p.y <= RULER) return { move: (t) => this.on.seek(t), tap: (t) => this.on.seek(t) };
    const tap = (t, at) => {
      const slip = at.y >= slipTop && at.y <= slipBottom && this.slipAt(t);
      if (slip) this.on.words(slip, at.shift); else { this.on.select(null); this.on.seek(t); }
    };
    if (p.touch) return this.panning({ tap });
    const origin = this.t(p.x);
    return { tap, move: (t) => this.on.select({ a: clamp(Math.min(origin, t), 0, this.duration), b: clamp(Math.max(origin, t), 0, this.duration) }) };
  }

  cursor(p) {
    const { edit } = this.model(), { slipTop, slipBottom } = this.lanes;
    if (p.y > RULER - 10 && this.bladeAt(p, edit.in, edit.out)) return 'ew-resize';
    if (p.y <= RULER) return 'col-resize';
    return p.y >= slipTop && p.y <= slipBottom && this.slipAt(this.t(p.x)) ? 'pointer' : 'text';
  }

  content() {
    const { ctx, height, width } = this, { edit, rows, levels, time, range, picked, flagged } = this.model();
    const { slipTop, slipBottom, waveTop, waveBottom } = this.lanes;
    const { in: a, out: b, cuts } = edit;
    const removed = (t) => t < a || t > b || cuts.some(([x, y]) => t >= x && t <= y);
    ctx.fillStyle = COLOURS.paper;
    ctx.fillRect(this.x(a), waveTop - 4, (b - a) * this.scale, waveBottom - waveTop + 8);
    // Where something was cut out, the mat shows through.
    for (const [x, y] of cuts) {
      const from = Math.max(this.x(Math.max(x, a)), -2), to = Math.min(this.x(Math.min(y, b)), width + 2);
      if (to <= from) continue;
      ctx.save();
      ctx.beginPath(); ctx.rect(from, waveTop - 4, to - from, waveBottom - waveTop + 8); ctx.clip();
      ctx.fillStyle = COLOURS.mat; ctx.fill();
      ctx.strokeStyle = COLOURS.strong; ctx.lineWidth = 1.5; ctx.beginPath();
      for (let d = Math.floor(from / 9) * 9 - height; d < to; d += 9) { ctx.moveTo(d, waveBottom + 4); ctx.lineTo(d + height, waveBottom + 4 - height); }
      ctx.stroke(); ctx.restore();
    }
    this.bars(levels, waveTop, waveBottom, (t) => (removed(t) ? COLOURS.faded : COLOURS.ink));
    if (range) {
      ctx.fillStyle = 'rgba(255,210,31,.55)';
      ctx.fillRect(this.x(range.a), RULER + 1, Math.max(2, (range.b - range.a) * this.scale), height - RULER - 1);
    }
    // Words lie on the mat as slips of paper. From further away a whole caption becomes one slip.
    const near = this.scale > 95;
    const slips = near
      ? rows.flatMap((row) => row.words.map((w) => ({ s: w.s, e: w.e, text: w.w, words: [w], gone: w.state !== 'on' })))
      : rows.map((row) => ({ s: row.s, e: row.words.at(-1).e, text: row.words.filter((w) => !w.hide).map((w) => w.w).join(' '), words: row.words, gone: row.state !== 'on' }));
    ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
    ctx.font = '600 14px "Sofia Sans", sans-serif';
    for (const slip of slips) {
      const x = this.x(slip.s), end = this.x(slip.e);
      if (end < 0) continue;
      if (x > width) break;
      const wide = Math.max(3, end - x - (near ? 1 : 2)), chosen = slip.words.every((w) => picked.has(w.id));
      const now = !slip.gone && time >= slip.s && time < slip.e;
      ctx.globalAlpha = slip.gone ? 0.38 : 1;
      ctx.fillStyle = chosen ? COLOURS.blade : now ? COLOURS.rosa : slip.words.every((w) => w.hide) ? COLOURS.line : COLOURS.paper;
      ctx.fillRect(x, slipTop, wide, slipBottom - slipTop);
      if (!chosen && !near) {
        ctx.fillStyle = COLOURS.blade;
        for (const w of slip.words) if (picked.has(w.id)) ctx.fillRect(this.x(w.s), slipTop, Math.max(2, (w.e - w.s) * this.scale), slipBottom - slipTop);
      }
      if (chosen) { ctx.strokeStyle = COLOURS.ink; ctx.lineWidth = 1.5; ctx.strokeRect(x + 0.75, slipTop + 0.75, wide - 1.5, slipBottom - slipTop - 1.5); }
      if (wide > 14) {
        ctx.save();
        ctx.beginPath(); ctx.rect(x, slipTop, wide - 3, slipBottom - slipTop); ctx.clip();
        ctx.fillStyle = now && !chosen ? COLOURS.paper : COLOURS.ink;
        ctx.fillText(slip.text, x + 5, (slipTop + slipBottom) / 2 + 1);
        ctx.restore();
      }
      ctx.fillStyle = COLOURS.rosa;
      for (const w of slip.words) if (flagged.has(w.id)) ctx.fillRect(this.x(w.s), slipBottom - 3, Math.max(2, (w.e - w.s) * this.scale), 3);
      ctx.globalAlpha = 1;
    }
    const active = this.drag?.blade || (this.hover && this.bladeAt(this.hover, a, b));
    this.blade(a, -1, active === 'in');
    this.blade(b, 1, active === 'out');
    this.playhead(time);
  }
}
