// The clip as text: pick words to fix, hide or cut out of the video.
import { computed, effect, html, useEffect, useRef, useState } from '/vendor/preact.js';
import { attempt, jobFor, post, toast } from '../api.js';
import { isCut, mark, outputTime, retype, sameWords, swapWord } from '../edits.js';
import { LANGUAGES, clock, languageName } from '../format.js';
import { app, narrow } from '../state.js';
import { Button, Dialog, Progress } from '../ui.js';

export function Transcript({ editor, player }) {
  const root = useRef(), dragging = useRef(false);
  const clip = editor.clip.value, words = editor.words.value, edit = editor.edit.value, picked = editor.picked.value, flagged = editor.flagged.value;
  const job = jobFor('transcribe', editor.project.id, clip.id);
  const list = editor.rows.value;

  // Follow playback without re-rendering the whole list on every frame.
  useEffect(() => {
    if (!player) return;
    const current = computed(() => { const t = player.time.value; return isCut(editor.edit.value, t) ? undefined : editor.wordAt(t)?.id; });
    return effect(() => {
      const id = current.value;
      root.current?.querySelector('.word.is-now')?.classList.remove('is-now');
      const el = id === undefined ? null : root.current?.querySelector(`[data-id="${id}"]`);
      if (!el) return;
      el.classList.add('is-now');
      if (!player.playing.value) return;
      // On phones the whole page scrolls below the pinned preview and tabs.
      const list = root.current.getBoundingClientRect(), at = el.getBoundingClientRect();
      const top = narrow.value ? document.querySelector('.desk .tabs').getBoundingClientRect().bottom : list.top;
      const bottom = narrow.value ? innerHeight : list.bottom;
      if (at.top < top + 20 || at.bottom > bottom - 60) (narrow.value ? window : root.current).scrollBy({ top: at.top - top - (bottom - top) / 3, behavior: 'smooth' });
    });
  }, [player, list]);

  const wordOf = (el) => { const id = el?.closest?.('[data-id]')?.dataset.id; return id === undefined ? null : words.find((w) => w.id === Number(id)); };
  const choose = (word, extend) => { editor.selectWord(word, extend); if (!extend) player?.seek(word.s + 0.01); };
  // A mouse selects by pressing and dragging. A finger may be scrolling, so it selects by tapping, and a long press extends.
  const press = useRef({});
  const down = (e) => {
    const word = wordOf(e.target);
    clearTimeout(press.current.timer);
    press.current = { mouse: e.pointerType === 'mouse' };
    if (!word || e.button) return;
    if (press.current.mouse) { dragging.current = true; e.target.releasePointerCapture?.(e.pointerId); choose(word, e.shiftKey); return; }
    if (picked.size) press.current.timer = setTimeout(() => { press.current.held = true; navigator.vibrate?.(12); editor.selectWord(word, true); }, 420);
  };
  const click = (e) => {
    const word = wordOf(e.target), { mouse, held } = press.current;
    if (word && !held && !(mouse && e.detail)) choose(word, e.shiftKey);
  };
  const move = (e) => { if (dragging.current && e.buttons) { const word = wordOf(e.target); if (word) editor.selectWord(word, true); } };
  useEffect(() => {
    const up = () => { dragging.current = false; clearTimeout(press.current.timer); };
    for (const kind of ['pointerup', 'pointercancel']) addEventListener(kind, up);
    return () => { for (const kind of ['pointerup', 'pointercancel']) removeEventListener(kind, up); };
  }, []);

  let body;
  if (job || clip.words_state === 'running') {
    body = html`<div class="empty"><${Progress} value=${job?.progress || 0} label=${job?.message || 'Altyazı sırada bekliyor'} onCancel=${job && (() => post(`/api/jobs/${job.id}/cancel`))} />
      <p>Bu sırada kadrajı ayarlayabilirsin.</p></div>`;
  } else if (!words.length) {
    const heard = clip.words_state === 'ready';
    body = html`<div class="empty"><p>${!heard ? 'Bu kesitin altyazısı henüz çıkarılmadı.' : LANGUAGES[clip.language] && clip.language !== 'auto' ? `Bu kesitte ${languageName(clip.language)} konuşma bulunamadı.` : 'Bu kesitte konuşma bulunamadı.'}</p>
      <${Listen} editor=${editor} action=${heard ? 'Tekrar dene' : 'Altyazıyı çıkar'} /></div>`;
  } else {
    body = list.map((row) => html`<p key=${`${row.key}-${row.words[0].id}`} class=${`row ${row.state}`}>
      <button type="button" class="row-time" title="Bu satırı seç" onClick=${() => { editor.selectWords(row.words); player?.seek(row.s + 0.01); }}>
        ${row.state === 'on' ? clock(outputTime(edit, row.s), true) : { cut: 'kesildi', before: 'önce', after: 'sonra' }[row.state]}</button>
      <span>${row.words.map((w) => html`<button key=${w.id} type="button" data-id=${w.id} tabindex=${picked.has(w.id) ? 0 : -1} aria-pressed=${picked.has(w.id)}
        class=${`word ${picked.has(w.id) ? 'is-picked' : ''} ${w.hide ? 'is-hidden' : ''} ${flagged.has(w.id) ? 'is-flagged' : ''}`}>${w.w}</button> `)}</span></p>`);
  }
  return html`<div class="transcript-list" ref=${root} onPointerDown=${down} onClick=${click} onPointerOver=${move} onContextMenu=${(e) => { if (!press.current.mouse) e.preventDefault(); }}>${body}</div>
    <${WordBar} editor=${editor} player=${player} />`;
}

/** Actions for the selected words. */
function WordBar({ editor, player }) {
  const bar = useRef();
  const words = editor.words.value, picked = editor.picked.value, edit = editor.edit.value;
  const at = words.flatMap((w, i) => (picked.has(w.id) ? [i] : []));
  const first = at[0], last = at.at(-1), chosen = at.map((i) => words[i]), text = chosen.map((w) => w.w).join(' ');
  const [draft, setDraft] = useState(null), input = useRef();
  useEffect(() => setDraft(null), [first, last]);
  // The bar opens over the lower lines, so make sure it does not cover what was just picked.
  useEffect(() => {
    const word = last === undefined ? null : document.querySelector(`.transcript [data-id="${words[last].id}"]`);
    if (!word || !bar.current) return;
    const hidden = word.getBoundingClientRect().bottom + 12 - bar.current.getBoundingClientRect().top;
    if (hidden > 0) (narrow.value ? window : bar.current.previousElementSibling).scrollBy({ top: hidden + 30, behavior: 'smooth' });
  }, [first, last]);
  useEffect(() => { editor.focusText = () => { input.current?.focus(); input.current?.select(); }; });
  if (!at.length) return null;
  const update = (next) => editor.change({ words: next });
  const commit = () => {
    if (draft === null || draft.trim() === text || !draft.trim()) { setDraft(null); return; }
    const next = retype(words, first, last, draft);
    update(next);
    setDraft(null);
    editor.picked.value = new Set(next.slice(first, last + 1 + next.length - words.length).map((w) => w.id));
    if (at.length === 1 && draft.trim().split(/\s+/).length === 1) {
      const more = sameWords(next, text, words[first].id);
      if (more.length) {
        const fixed = draft.trim(), ids = new Set(more.map((w) => w.id));
        toast(`"${text}" ${more.length} yerde daha geçiyor.`, 'info', { label: 'Hepsini düzelt', run: () => editor.change({ words: editor.words.value.map((w) => (ids.has(w.id) ? { ...w, w: swapWord(w.w, fixed) } : w)) }) });
      }
    }
  };
  const allHidden = chosen.every((w) => w.hide), bleeped = chosen.every((w) => editor.flagged.value.has(w.id)), split = chosen[0].br;
  const bleep = () => {
    if (!bleeped && edit.audio.censor === 'off') editor.change({ words: mark(words, picked, 'bleep', true), edit: { ...edit, audio: { ...edit.audio, censor: 'bleep' } } });
    else update(mark(words, picked, 'bleep', !bleeped));
  };
  return html`<div class="wordbar" ref=${bar} role="toolbar" aria-label="Seçili kelimeler">
    ${at.length === 1 && html`<p class="note touch-only">Seçimi uzatmak için son kelimeye basılı tut.</p>`}
    <input ref=${input} type="text" aria-label="Seçili metin" value=${draft ?? text} onInput=${(e) => setDraft(e.target.value)} onBlur=${commit}
      onKeyDown=${(e) => { if (e.key === 'Enter') { commit(); e.target.blur(); } if (e.key === 'Escape') { setDraft(null); e.target.blur(); } }} />
    <div>
      <${Button} kind="solid" icon="scissors" onClick=${editor.cutSelection} label=${editor.selectionIsCut ? 'Videoya geri koy' : 'Bu sözleri videodan kes (Delete)'}>${editor.selectionIsCut ? 'Geri koy' : 'Videodan kes'}<//>
      <${Button} icon=${allHidden ? 'eye' : 'hidden'} onClick=${() => update(mark(words, picked, 'hide', allHidden ? undefined : true))} label="Söz videoda kalır, yalnızca altyazıda görünmez">${allHidden ? 'Göster' : 'Yazıda gizle'}<//>
      <${Button} onClick=${bleep} label="Sözün sesini sansürle">${bleeped ? 'Sansürü kaldır' : 'Sansürle'}<//>
      <${Button} onClick=${() => update(mark(words, new Set([chosen[0].id]), 'br', split ? undefined : true))} label="Altyazıyı bu kelimeden böl">${split ? 'Bölmeyi kaldır' : 'Buradan böl'}<//>
      <${Button} onClick=${() => { editor.setEdge('in', chosen[0].s - 0.08); player.seek(chosen[0].s - 0.08); }}>Klip burada başlasın<//>
      <${Button} onClick=${() => editor.setEdge('out', chosen.at(-1).e + 0.15)}>Klip burada bitsin<//>
    </div>
  </div>`;
}

/** Starts the captions over. Listening for the wrong language gives empty or invented text, so the choice sits right here. */
function Listen({ editor, action, kind = 'plain', onStart }) {
  const { clip, project } = editor;
  const [language, setLanguage] = useState(clip.value.language || project.language || project.source.language || app.value.settings.language);
  const start = () => attempt(async () => { await editor.save(); await post(`${editor.base}/transcribe`, { language }); onStart?.(); });
  return html`<div class="listen">
    <label>Konuşulan dil <select value=${language} onChange=${(e) => setLanguage(e.target.value)}>
      ${[...new Set([...Object.keys(LANGUAGES), language])].map((code) => html`<option key=${code} value=${code} selected=${code === language}>${languageName(code)}</option>`)}</select></label>
    <${Button} kind=${kind} onClick=${start}>${action}<//>
  </div>`;
}

export function TranscriptMenu({ editor }) {
  const [open, setOpen] = useState(false), clip = editor.clip.value;
  if (clip.words_state !== 'ready' || !editor.words.value.length) return null;
  return html`<${Button} kind="quiet" icon="refresh" label="Altyazıyı baştan çıkar" onClick=${() => setOpen(true)} />
    ${open && html`<${Dialog} title="Altyazıyı baştan çıkar" onClose=${() => setOpen(false)}>
      <p>Konuşma yeniden dinlenir. Kelimelerde yaptığın düzeltmeler silinir.</p>
      <${Listen} editor=${editor} action="Baştan çıkar" kind="solid" onStart=${() => setOpen(false)} />
    <//>`}`;
}
