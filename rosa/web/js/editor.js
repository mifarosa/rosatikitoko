// State of one clip while it is being edited: history, autosave and live captions.
import { batch, computed, signal } from '/vendor/preact.js';
import { get, post, toast } from './api.js';
import * as E from './edits.js';

let settling = Promise.resolve();
/** Resolves once the last edits are on the server, so another page never reads an older version. */
export const saved = () => settling;

export class Editor {
  constructor(project, clip) {
    this.project = project;
    this.base = `/api/projects/${project.id}/clips/${clip.id}`;
    this.clip = signal(clip);
    this.edit = signal(clip.edit);
    this.words = signal(clip.words);
    this.groups = signal([]);
    this.script = signal('');
    this.flagged = signal(new Set());
    this.problem = signal('');
    this.picked = signal(new Set()); // Selected words.
    this.range = signal(null); // Selected stretch of time.
    this.past = signal([]);
    this.next = signal([]);
    this.unsaved = {};
    this.length = computed(() => E.kept(this.edit.value) / this.edit.value.speed);
    this.rows = computed(() => E.captionRows(this.words.value, this.groups.value, this.edit.value));
    this.wordAt = (t) => this.words.value.find((w) => t >= w.s && t < w.e);
    this.buildCaptions();
  }

  get media() { return this.clip.value.media; }

  // Changing ---------------------------------------------------------------------------------------------------------

  /** Apply a change. Changes with the same key in quick succession become a single undo step. */
  change({ edit, words }, key = null) {
    const now = performance.now(), before = { edit: this.edit.value, words: this.words.value };
    const same = key && key === this.lastKey && now - this.lastAt < 1200;
    this.lastKey = key;
    this.lastAt = now;
    batch(() => {
      if (!same) this.past.value = [...this.past.value.slice(-199), before];
      if (this.next.value.length) this.next.value = [];
      this.apply({ edit, words });
    });
  }

  /** End of a drag: the next change starts a new undo step. */
  seal = () => { this.lastKey = null; };

  put(path, value, key = path.join('.')) { this.change({ edit: E.put(this.edit.value, path, value) }, key); }

  apply({ edit, words }) {
    if (edit && edit !== this.edit.value) { this.edit.value = edit; this.unsaved.edit = true; }
    if (words && words !== this.words.value) { this.words.value = words; this.unsaved.words = true; }
    this.buildCaptions();
    this.saveSoon();
  }

  undo = () => this.travel(this.past, this.next);
  redo = () => this.travel(this.next, this.past);
  travel(from, to) {
    const step = from.value.at(-1);
    if (!step) return;
    batch(() => {
      to.value = [...to.value, { edit: this.edit.value, words: this.words.value }];
      from.value = from.value.slice(0, -1);
      this.clearSelection();
      this.apply(step);
    });
    this.seal();
  }

  // Cutting ----------------------------------------------------------------------------------------------------------

  setEdge(side, t) { this.change({ edit: E.moveEdge(this.edit.value, side, t, this.media.duration) }, `edge-${side}`); }

  clearSelection() { this.picked.value = new Set(); this.range.value = null; }

  /** The stretch of time covered by the current selection, or null. */
  selected() {
    if (this.range.value) return [this.range.value.a, this.range.value.b];
    const words = this.words.value, ids = this.picked.value;
    const at = words.flatMap((w, i) => (ids.has(w.id) ? [i] : []));
    return at.length ? E.wordRange(words, at[0], at.at(-1)) : null;
  }

  get selectionIsCut() {
    const s = this.selected();
    return Boolean(s) && E.isCut(this.edit.value, (s[0] + s[1]) / 2);
  }

  cutSelection = () => {
    const s = this.selected(), edit = this.edit.value;
    if (!s) return;
    if (this.selectionIsCut) {
      this.change({ edit: { ...edit, cuts: E.restore(edit.cuts, ...s) } });
      return;
    }
    const cuts = E.addCuts(edit.cuts, [s]);
    if (E.kept({ ...edit, cuts }) < E.SHORTEST) { toast('Bunu da kesersen geriye video kalmıyor.', 'error'); return; }
    this.change({ edit: { ...edit, cuts } });
    this.clearSelection();
  };

  /** Select words inside a stretch of time dragged on the mat. */
  selectRange(range) {
    batch(() => {
      this.range.value = range;
      this.picked.value = new Set(range ? this.words.value.filter((w) => (w.s + w.e) / 2 >= range.a && (w.s + w.e) / 2 <= range.b).map((w) => w.id) : []);
    });
  }

  selectWord(word, extend = false) {
    const words = this.words.value, anchor = words.findIndex((w) => w.id === this.anchor), at = words.findIndex((w) => w.id === word.id);
    batch(() => {
      this.range.value = null;
      if (extend && anchor >= 0) this.picked.value = new Set(words.slice(Math.min(anchor, at), Math.max(anchor, at) + 1).map((w) => w.id));
      else { this.anchor = word.id; this.picked.value = new Set([word.id]); }
    });
  }

  selectWords(words, extend = false) {
    if (!extend) this.selectWord(words[0]);
    this.selectWord(words.at(-1), true);
  }

  // Captions ---------------------------------------------------------------------------------------------------------

  /** Ask the server for the caption script. Only one request runs at a time; the last state always wins. */
  async buildCaptions() {
    if (this.building) { this.stale = true; return; }
    this.building = true;
    do {
      this.stale = false;
      try {
        const made = await post(`${this.base}/captions`, { edit: this.edit.value, words: this.words.value });
        if (this.closed) return;
        batch(() => {
          this.script.value = made.ass;
          this.groups.value = made.groups;
          this.flagged.value = new Set(made.flagged);
          this.problem.value = '';
        });
      } catch (error) {
        this.problem.value = error.message;
      }
    } while (this.stale);
    this.building = false;
  }

  // Saving -----------------------------------------------------------------------------------------------------------

  saveSoon() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.save(), 500);
  }

  patchClip(values) {
    this.clip.value = { ...this.clip.value, ...values };
    Object.assign(this.unsaved, values);
    this.saveSoon();
  }

  /** Save what changed. Resolves once the server has everything, so sharing never uses an old version. */
  async save(leaving = false) {
    clearTimeout(this.timer);
    if (this.saving) await this.saving;
    const { edit, words, ...rest } = this.unsaved, body = { ...rest };
    if (edit) body.edit = this.edit.value;
    if (words) body.words = this.words.value;
    if (!Object.keys(body).length) return;
    this.unsaved = {};
    this.saving = (async () => {
      const text = JSON.stringify(body);
      const reply = await fetch(this.base, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: text, keepalive: leaving && text.length < 60000 });
      if (!reply.ok) throw new Error((await reply.json().catch(() => null))?.detail?.toString() || 'Değişiklik kaydedilemedi.');
      const fresh = await reply.json();
      if (!this.closed) this.clip.value = { ...this.clip.value, exports: fresh.exports };
    })();
    try {
      await this.saving;
    } catch (error) {
      this.unsaved = { ...rest, ...(edit && { edit }), ...(words && { words }), ...this.unsaved };
      if (!leaving) { toast(`Değişiklik kaydedilemedi. ${error.message}`, 'error'); this.timer = setTimeout(() => this.save(), 4000); }
    } finally {
      this.saving = null;
    }
  }

  /** Take over what background work finished, without touching what the user changed meanwhile. */
  async sync() {
    const old = this.clip.value, fresh = await get(this.base);
    if (this.closed) return null;
    batch(() => {
      this.clip.value = { ...fresh, name: this.unsaved.name ?? fresh.name, post: this.unsaved.post ?? fresh.post };
      if (fresh.words_state === 'ready' && old.words_state !== 'ready') {
        this.words.value = fresh.words;
        this.past.value = this.past.value.map((step) => ({ ...step, words: fresh.words }));
        this.next.value = [];
        this.clearSelection();
      }
      if (fresh.faces_done && !old.faces_done && !this.unsaved.edit) {
        this.edit.value = { ...this.edit.value, layout: fresh.edit.layout };
        this.past.value = this.past.value.map((step) => ({ ...step, edit: { ...step.edit, layout: fresh.edit.layout } }));
        const found = { split: 'Köşedeki kamera bulundu, kadraj ikiye bölündü.', track: 'Yüz bulundu, kadraj onu takip ediyor.' }[fresh.edit.layout.mode];
        if (found && old.edit.layout.mode !== fresh.edit.layout.mode) toast(found);
      }
    });
    this.buildCaptions();
    return fresh;
  }

  close() {
    this.closed = true;
    settling = this.save(true);
  }
}
