import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as E from '../../rosa/web/js/edits.js';
import { clock, findLink, parseClock, searchable } from '../../rosa/web/js/format.js';
import { camRect, cover, fitSize, regions, splitCells, trackX } from '../../rosa/web/js/framing.js';

const edit = { in: 1, out: 11, cuts: [[3, 4], [3.5, 5]], speed: 1 };
const words = ['bir', 'iki', 'üç', 'dört'].map((w, i) => ({ id: i, s: i, e: i + 0.8, w }));

test('cuts merge and can be put back', () => {
  assert.deepEqual(E.mergeCuts(edit.cuts), [[3, 5]]);
  assert.equal(E.kept(edit), 8);
  assert.deepEqual(E.restore([[3, 5]], 3.5, 4), [[3, 3.5], [4, 5]]);
  assert.deepEqual(E.restore([[3, 5]], 2, 9), []);
});

test('playback skips what was cut', () => {
  assert.equal(E.nextKept(edit, 0), 1);
  assert.equal(E.nextKept(edit, 3.2), 5);
  assert.equal(E.nextKept(edit, 11), null);
  assert.equal(E.outputTime({ ...edit, speed: 2 }, 6), 1.5);
});

test('edges keep a minimum length and stay inside', () => {
  assert.equal(E.moveEdge(edit, 'in', 50, 20).in, 10.5);
  assert.equal(E.moveEdge(edit, 'out', 50, 20).out, 20);
});

test('cutting words never clips their neighbours', () => {
  const [a, b] = E.wordRange(words, 1, 2);
  assert.ok(a >= words[0].e && a <= words[1].s && b >= words[2].e && b <= words[3].s);
});

test('retyping keeps timing when the word count matches', () => {
  const same = E.retype(words, 1, 1, 'İki!');
  assert.deepEqual([same[1].w, same[1].s, same[1].id], ['İki!', 1, 1]);
  const more = E.retype(words, 1, 1, 'iki buçuk');
  assert.equal(more.length, 5);
  assert.equal(new Set(more.map((w) => w.id)).size, 5);
  assert.ok(more[1].e <= more[2].s + 1e-9 && more[2].e <= 1.8 + 1e-9);
  assert.equal(E.retype(words, 1, 1, '  '), words);
});

test('same misheard word is found despite case and punctuation', () => {
  const list = [{ id: 0, w: 'Kik' }, { id: 1, w: 'kik,' }, { id: 2, w: 'kikir' }];
  assert.deepEqual(E.sameWords(list, 'Kik', 0).map((w) => w.id), [1]);
  assert.equal(E.swapWord('kik,', 'Kick'), 'Kick,');
  assert.equal(E.swapWord('"kik"', 'Kick.'), '"Kick"');
});

test('rows follow the captions, and what is not shown keeps its place', () => {
  const said = 'a b c d e f g h'.split(' ').map((w, i) => ({ id: i, s: i, e: i + 0.8, w }));
  said[3].hide = true;
  const rows = (groups, change = {}) => E.captionRows(said, groups.map((ids) => ({ ids })), { in: 1, out: 7, cuts: [[4, 5]], ...change })
    .map((r) => `${r.state}:${r.words.map((w) => w.w).join('')}`);
  assert.deepEqual(rows([[1, 2], [5, 6]]), ['before:a', 'on:bcd', 'cut:e', 'on:fg', 'after:h']);
  // The clip starts in the middle of "b": its caption still counts as shown.
  assert.deepEqual(rows([[1, 2], [5, 6]], { in: 1.45 }), ['before:a', 'on:bcd', 'cut:e', 'on:fg', 'after:h']);
  // A hidden word right after a cut must not look cut.
  said[5].hide = true;
  assert.deepEqual(rows([[1, 2], [6]]), ['before:a', 'on:bcd', 'cut:e', 'on:f', 'on:g', 'after:h']);
});

test('times', () => {
  assert.equal(clock(3725.4), '1:02:05');
  assert.equal(clock(59.96, true), '1:00.0');
  assert.equal(parseClock('1:02:05'), 3725);
  assert.equal(parseClock('45,5'), 45.5);
  assert.equal(parseClock('abc'), null);
  assert.equal(searchable('IŞIK Şöyle'), 'isik soyle');
});

test('framing matches the renderer', () => {
  // The same numbers are checked against rosa/media/framing.py in tests/test_logic.py.
  assert.deepEqual(splitCells(0.36), [690, 1230]);
  const crop = cover(1920, 1080, 1080, 1920, 0.25, 0.5, 1);
  assert.deepEqual([crop.w, crop.h, crop.x, crop.y], [607.5, 1080, 328.125, 0]);
  const cam = camRect(1920, 1080, { x: 0.95, y: 0.95, w: 0.4 }, 690);
  assert.ok(Math.abs(cam.w - 768) < 1e-6 && Math.abs(cam.x - 1152) < 1e-6);
  assert.equal(fitSize(1920, 1080, 4).h, 1920);
  assert.equal(trackX([{ t: 0, x: 0.2 }, { t: 1, x: 0.8 }], 0.5), 0.5);
  const layout = { mode: 'split', split: { ratio: 0.36, cam_first: true, cam: { x: 0, y: 0, w: 0.3 }, game: { x: 0.5, y: 0.5, zoom: 1 } } };
  assert.deepEqual(regions(layout, [], 1920, 1080, 0).map((r) => [r.id, r.dst.y, r.dst.h]), [['game', 690, 1230], ['cam', 0, 690]]);
});

test('finds the address inside pasted text', () => {
  assert.equal(findLink('https://kick.com/yayinci/videos/1a2b-3c'), 'https://kick.com/yayinci/videos/1a2b-3c');
  assert.equal(findLink('Şuna bak (https://youtu.be/dQw4w9WgXcQ?si=ab_1).'), 'https://youtu.be/dQw4w9WgXcQ?si=ab_1');
  assert.equal(findLink(' m.youtube.com/watch?v=dQw4w9WgXcQ '), 'https://m.youtube.com/watch?v=dQw4w9WgXcQ');
  assert.equal(findLink('clips.twitch.tv/BirKlip'), 'https://clips.twitch.tv/BirKlip');
  assert.equal(findLink('C:\\Videolar\\youtube.com yayını.mp4'), null);
  assert.equal(findLink('/home/ben/kick.com/video.mp4'), null);
  assert.equal(findLink('merhaba'), null);
});
