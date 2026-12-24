// Pure helpers for changing an edit. No DOM and no network, so they can be tested directly.
import { clamp } from './format.js';

export const SHORTEST = 0.5; // Seconds a clip must keep.

/** Immutable nested update: put(edit, ['captions', 'size'], 80). */
export function put(target, [head, ...rest], value) {
  const copy = Array.isArray(target) ? [...target] : { ...target };
  copy[head] = rest.length ? put(target[head], rest, value) : value;
  return copy;
}

/** Sorted, merged cuts. */
export function mergeCuts(cuts) {
  const out = [];
  for (const [a, b] of [...cuts].filter(([x, y]) => y - x > 0.01).sort((x, y) => x[0] - y[0])) {
    const last = out.at(-1);
    if (last && a <= last[1] + 0.02) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}

export const addCuts = (cuts, more) => mergeCuts([...cuts, ...more]);

/** Put a removed range back. */
export function restore(cuts, a, b) {
  const out = [];
  for (const [x, y] of cuts) {
    if (y <= a || x >= b) { out.push([x, y]); continue; }
    if (x < a) out.push([x, a]);
    if (y > b) out.push([b, y]);
  }
  return out;
}

/** Seconds that remain between in and out. */
export function kept(edit) {
  const lost = mergeCuts(edit.cuts).reduce((sum, [a, b]) => sum + Math.max(0, Math.min(b, edit.out) - Math.max(a, edit.in)), 0);
  return Math.max(0, edit.out - edit.in - lost);
}

export const isCut = (edit, t) => edit.cuts.some(([a, b]) => t >= a && t < b);

/** First moment at or after t that is still in the video, or null at the end. */
export function nextKept(edit, t) {
  t = Math.max(t, edit.in);
  for (const [a, b] of mergeCuts(edit.cuts)) if (t >= a - 0.005 && t < b) t = b;
  return t >= edit.out - 0.02 ? null : t;
}

/** Position inside the finished video. */
export function outputTime(edit, t) {
  return kept({ ...edit, out: clamp(t, edit.in, edit.out) }) / edit.speed;
}

export function moveEdge(edit, side, t, duration) {
  if (side === 'in') return { ...edit, in: clamp(t, 0, edit.out - SHORTEST) };
  return { ...edit, out: clamp(t, edit.in + SHORTEST, duration) };
}

/**
 * Time range that removes a run of words. Edges sit between neighbouring words, so nothing is clipped and
 * the pause belonging to the words disappears with them.
 */
export function wordRange(words, first, last) {
  const before = words[first - 1], after = words[last + 1], a = words[first], b = words[last];
  const start = before ? Math.max(before.e, a.s - 0.06) : Math.max(0, a.s - 0.06);
  const end = after ? Math.min(after.s, b.e + 0.25) : b.e + 0.12;
  return [Math.min(start, a.s), Math.max(end, b.e)];
}

/** Replace a run of words with typed text. Same word count keeps the original timing. */
export function retype(words, first, last, text) {
  const tokens = text.trim().split(/\s+/).filter(Boolean), old = words.slice(first, last + 1);
  if (!tokens.length) return words;
  const taken = new Set(words.map((w) => w.id));
  let next = Math.max(-1, ...taken) + 1;
  let fresh;
  if (tokens.length === old.length) {
    fresh = old.map((w, i) => {
      const { bleep, ...rest } = w; // A corrected word is judged again by the profanity list.
      return tokens[i] === w.w ? w : { ...rest, w: tokens[i] };
    });
  } else {
    const start = old[0].s, span = old.at(-1).e - start, total = tokens.reduce((n, t) => n + t.length + 1, 0);
    let used = 0;
    fresh = tokens.map((w, i) => {
      const s = start + (span * used) / total;
      used += w.length + 1;
      return { ...(i === 0 && old[0].br ? { br: true } : {}), id: i < old.length ? old[i].id : next++, s: Number(s.toFixed(3)), e: Number((start + (span * used) / total).toFixed(3)), w };
    });
  }
  return [...words.slice(0, first), ...fresh, ...words.slice(last + 1)];
}

/** Set or clear a flag on some words. */
export function mark(words, ids, key, value) {
  return words.map((w) => {
    if (!ids.has(w.id)) return w;
    const { [key]: _, ...rest } = w;
    return value === undefined ? rest : { ...rest, [key]: value };
  });
}

const plain = (word) => word.toLocaleLowerCase('tr').replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');

/** Other places where the same misheard word occurs. */
export function sameWords(words, original, exceptId) {
  const key = plain(original);
  return key ? words.filter((w) => w.id !== exceptId && plain(w.w) === key) : [];
}

/** Swap the letters of a word but keep the punctuation around it. */
export function swapWord(word, replacement) {
  const [, head, tail] = word.match(/^([^\p{L}\p{N}]*).*?([^\p{L}\p{N}]*)$/su);
  return head + plainCase(replacement) + tail;
}
const plainCase = (word) => word.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');

/**
 * Words grouped the way they appear on screen: [{ key, state, s, words }]. Words that are not shown keep their
 * place; state is 'on', 'cut', 'before' (the clip starts later) or 'after'.
 */
export function captionRows(words, groups, edit) {
  const owner = new Map();
  groups.forEach((g, i) => g.ids.forEach((id) => owner.set(id, i)));
  const out = [];
  for (const w of words) {
    const middle = (w.s + w.e) / 2;
    const state = middle < edit.in ? 'before' : middle > edit.out ? 'after' : isCut(edit, middle) ? 'cut' : 'on';
    const last = out.at(-1);
    // Hidden words stay in the row they were spoken in. A stretch cut out of the middle of a caption gets its own row.
    const key = owner.has(w.id) ? `g${owner.get(w.id)}` : state !== 'on' ? state : last?.state === 'on' ? last.key : 'loose';
    if (last?.key !== key) out.push({ key, state: owner.has(w.id) ? 'on' : state, s: w.s, words: [] });
    out.at(-1).words.push({ ...w, state });
  }
  return out;
}
