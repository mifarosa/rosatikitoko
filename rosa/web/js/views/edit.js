// "Düzenle": preview, transcript, settings and the mat of one clip.
import { computed, effect, html, signal, useEffect, useMemo, useRef, useState } from '/vendor/preact.js';
import { attempt, get, jobFor, listen, post, remove } from '../api.js';
import { Editor } from '../editor.js';
import { isCut, nextKept, outputTime } from '../edits.js';
import { clock, length } from '../format.js';
import { ClipMat, Levels } from '../mat.js';
import { Player } from '../player.js';
import { Preview, TikTokOverlay } from '../preview.js';
import { Header } from '../shell.js';
import { go, links, narrow } from '../state.js';
import { Button, Dialog, Progress, Tabs, useShortcuts } from '../ui.js';
import { PlayButton, PlayerState } from './find.js';
import { CaptionStyle, Framing, Sound, Texts } from './inspector.js';
import { Transcript, TranscriptMenu } from './transcript.js';

const showOverlay = signal(false);

export function Edit({ pid, cid }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const load = () => attemptLoad(pid, cid).then(setData, (e) => setError(e.message));
  useEffect(() => { load(); }, [pid, cid]);
  // While the clip is being cut there is no editor yet, so this page watches for the result itself.
  const waiting = data && data.clip.status !== 'ready';
  useEffect(() => {
    if (!waiting) return;
    return listen((kind, d) => { if (kind === 'reconnect' || (kind === 'clip' && d.clip === cid) || (kind === 'project' && d.id === pid)) load(); });
  }, [waiting, pid, cid]);

  if (error) return html`<${Header} /><main class="blank"><p>${error}</p><a class="button plain" href=${links.home}>Ana sayfaya dön</a></main>`;
  if (!data) return html`<${Header} title="" /><main class="blank" aria-busy="true"></main>`;
  const { project, clip } = data;
  if (waiting) return html`<${Header} title=${project.source.title} /><${Preparing} project=${project} clip=${clip} />`;
  return html`<${Desk} key=${`${cid}-${clip.media.version}`} project=${project} clip=${clip} />`;
}

async function attemptLoad(pid, cid) {
  const project = await get(`/api/projects/${pid}`), clip = project.clips.find((c) => c.id === cid);
  if (!clip) throw new Error('Bu klip artık yok.');
  return { project, clip };
}

function Preparing({ project, clip }) {
  const base = `/api/projects/${project.id}/clips/${clip.id}`, job = jobFor('section', project.id, clip.id);
  if (clip.status === 'failed') {
    return html`<main class="blank"><h1>Kesit alınamadı</h1><p>${clip.error}</p><div class="group">
      <${Button} kind="primary" onClick=${() => attempt(() => post(`${base}/prepare`))}>Tekrar dene<//>
      <${Button} onClick=${() => attempt(async () => { await remove(base); go(links.find(project.id)); })}>Klibi sil<//></div></main>`;
  }
  return html`<main class="blank"><div class="cutter is-cut is-moving" aria-hidden="true"><img src=${`/api/projects/${project.id}/thumb`} alt="" /><div class="cutter-off left"></div><div class="cutter-off right"></div><div class="cutter-window"><i></i><i></i></div></div>
    <${Progress} value=${job?.progress || 0} label=${job?.message || 'Kesit hazırlanıyor'} onCancel=${job && (() => post(`/api/jobs/${job.id}/cancel`))} />
    <p>${project.source.kind === 'link' ? 'Videonun tamamı değil, yalnızca seçtiğin bölüm iniyor.' : 'Seçtiğin bölüm düzenlemeye hazırlanıyor.'} Beklerken <a href=${links.find(project.id)}>yeni anlar arayabilirsin</a>.</p></main>`;
}

function Desk({ project, clip }) {
  const editor = useMemo(() => new Editor(project, clip), []);
  const [player, setPlayer] = useState(null);
  const [panel, setPanel] = useState(narrow.value ? 'metin' : 'kadraj');
  const [help, setHelp] = useState(false);
  const video = useRef(), canvas = useRef(), mat = useRef(), levels = useRef(null);

  useEffect(() => {
    const p = new Player(video.current);
    p.file(`${editor.base}/media?v=${clip.media.version}`);
    p.seek(clip.edit.in);
    p.onTick = (t) => {
      const edit = editor.edit.value, to = nextKept(edit, t);
      if (to === null) { p.pause(); p.seek(edit.in); } else if (to > t + 0.01) p.seek(to);
      censor(editor, p, t);
      mat.current?.follow(p.time.value);
    };
    const speed = effect(() => { video.current.playbackRate = editor.edit.value.speed; });
    // After a cut the playhead waits where the two sides meet, not inside the removed part.
    let { cuts } = clip.edit;
    const hop = effect(() => {
      const edit = editor.edit.value, t = p.time.peek();
      if (edit.cuts === cuts) return;
      cuts = edit.cuts;
      if (!p.playing.peek() && isCut(edit, t)) p.seek(nextKept(edit, t) ?? edit.in);
    });
    setPlayer(p);
    const leave = () => editor.save(true);
    addEventListener('pagehide', leave);
    const stop = listen((kind, d) => { if (kind === 'reconnect' || (kind === 'clip' && d.clip === clip.id)) editor.sync().catch(() => {}); });
    return () => { stop(); speed(); hop(); removeEventListener('pagehide', leave); quietBeep(); p.close(); editor.close(); };
  }, []);

  useEffect(() => {
    if (!player) return;
    get(`${editor.base}/levels`).then((r) => { levels.current = Levels.decode(r); mat.current?.redraw(); }, () => {});
    const read = () => ({
      edit: editor.edit.value, words: editor.words.value, rows: editor.rows.value, time: player.time.value, range: editor.range.value, picked: editor.picked.value, flagged: editor.flagged.value, levels: levels.current,
    });
    const view = new ClipMat(canvas.current, editor.media.duration, read, {
      seek: (t) => player.seek(t),
      mark: (side, t) => { editor.setEdge(side, t); player.seek(side === 'in' ? editor.edit.value.in : editor.edit.value.out - 0.05); },
      // Wait where the change can be heard: at the new start, or shortly before the new end.
      done: (side) => {
        editor.seal();
        const edit = editor.edit.value;
        player.seek(nextKept(edit, side === 'in' ? edit.in : edit.out - 2) ?? edit.in);
      },
      select: (range) => editor.selectRange(range),
      words: (words, extend) => { editor.selectWords(words, extend); if (!extend) player.seek(words[0].s + 0.01); },
    });
    mat.current = view;
    view.frame(clip.edit.in, clip.edit.out, 0.05);
    const stop = effect(() => { read(); view.redraw(); });
    return () => { stop(); view.close(); };
  }, [player]);

  const toggle = () => {
    if (!player) return;
    if (player.video.paused) {
      const from = nextKept(editor.edit.value, player.time.value);
      player.seek(from ?? editor.edit.value.in);
      wakeBeep();
    }
    player.toggle();
  };
  const step = (by) => { player.seek(player.time.value + by); mat.current.follow(player.time.value); };
  const escape = () => editor.clearSelection();
  useShortcuts({
    ' ': toggle, Delete: editor.cutSelection, Backspace: editor.cutSelection, x: editor.cutSelection, Escape: escape,
    'mod+z': editor.undo, 'mod+shift+z': editor.redo, 'mod+y': editor.redo, Enter: () => editor.focusText?.(),
    i: () => editor.setEdge('in', player.time.value), o: () => editor.setEdge('out', player.time.value),
    ArrowLeft: () => step(-1), ArrowRight: () => step(1), ',': () => step(-1 / editor.media.fps_exact), '.': () => step(1 / editor.media.fps_exact),
    Home: () => player.seek(editor.edit.value.in), t: () => { showOverlay.value = !showOverlay.value; }, 'shift+?': () => setHelp(true),
  });

  // On phones the page itself scrolls; a new panel starts at its top, right below the pinned controls.
  const choosePanel = (key) => {
    setPanel(key);
    if (narrow.value) scrollTo(0, Math.min(scrollY, canvas.current.offsetHeight + document.querySelector('.top').offsetHeight));
  };
  const share = async () => { await editor.save(); go(links.share(project.id, clip.id)); };
  const tabs = [...(narrow.value ? [['metin', 'Metin']] : []), ['kadraj', 'Kadraj'], ['altyazi', 'Altyazı'], ['yazi', 'Yazılar'], ['ses', 'Ses']];
  const shown = !narrow.value && panel === 'metin' ? 'kadraj' : panel;
  return html`<div class="desk" data-panel=${shown}>
    <${Header} title=${project.source.title} onShare=${share} />
    <main class="desk-main">
      <section class="transcript" aria-label="Konuşma metni">
        <header><${Name} editor=${editor} /><${TranscriptMenu} editor=${editor} /></header>
        <${Transcript} editor=${editor} player=${player} />
      </section>
      <section class="stage" aria-label="Önizleme">
        <video ref=${video} class="hidden-video" playsinline preload="auto"></video>
        <${Preview} editor=${editor} player=${player}>
          ${showOverlay.value && html`<${TikTokOverlay} />`}
          ${player && html`<${CutNote} editor=${editor} player=${player} /><${PlayerState} player=${player} /><${Tap} onTap=${toggle} />`}
        <//>
        <button type="button" class="link overlay-toggle" aria-pressed=${showOverlay.value} onClick=${() => { showOverlay.value = !showOverlay.value; }}>${showOverlay.value ? 'TikTok düğmelerini gizle' : 'TikTok düğmeleriyle gör'}</button>
      </section>
      <aside class="inspector">
        <${Tabs} label="Klip ayarları" value=${shown} onChange=${choosePanel} tabs=${tabs} />
        <div class="side-body" role="tabpanel">
          ${shown === 'kadraj' && html`<${Framing} editor=${editor} player=${player} />`}
          ${shown === 'altyazi' && html`<${CaptionStyle} editor=${editor} />`}
          ${shown === 'yazi' && html`<${Texts} editor=${editor} />`}
          ${shown === 'ses' && html`<${Sound} editor=${editor} />`}
        </div>
      </aside>
      <section class="dock" aria-label="Zaman çizelgesi">
        <div class="transport">
          <div class="group">
            <${Button} kind="quiet" icon="undo" label="Geri al (Ctrl+Z)" disabled=${!editor.past.value.length} onClick=${editor.undo} />
            <${Button} kind="quiet" icon="redo" label="Yinele (Ctrl+Shift+Z)" disabled=${!editor.next.value.length} onClick=${editor.redo} />
          </div>
          <div class="group">
            ${player && html`<${PlayButton} player=${{ playing: player.playing, toggle }} /><${Position} editor=${editor} player=${player} />`}
          </div>
          <div class="group end">
            <${CutButton} editor=${editor} />
            <${Button} kind="quiet" onClick=${() => mat.current.frame(editor.edit.value.in, editor.edit.value.out, 0.05)}>Klibi sığdır<//>
            <${Button} kind="quiet" icon="help" label="Kısayollar" onClick=${() => setHelp(true)} />
          </div>
        </div>
        <canvas ref=${canvas} class="mat clip" aria-hidden="true"></canvas>
      </section>
    </main>
    ${help && html`<${Shortcuts} onClose=${() => setHelp(false)} />`}
  </div>`;
}

function Name({ editor }) {
  return html`<input class="clip-name" type="text" aria-label="Klibin adı" maxlength="200" value=${editor.clip.value.name}
    onChange=${(e) => editor.patchClip({ name: e.target.value.trim() || 'Klip' })} onKeyDown=${(e) => e.key === 'Enter' && e.target.blur()} />`;
}

function Position({ editor, player }) {
  const edit = editor.edit.value;
  return html`<span class="clock"><b>${clock(outputTime(edit, player.time.value), true)}</b> / ${clock(editor.length.value, true)}</span>`;
}

function CutButton({ editor }) {
  editor.edit.value; // Selection state depends on the cuts as well.
  const selected = editor.selected();
  if (!selected) return html`<span class="hint">Kesmek için matın üstünde sürükle ya da metinden kelime seç.</span>`;
  const cut = editor.selectionIsCut;
  return html`<${Button} kind="solid" icon="scissors" onClick=${editor.cutSelection} label="Seçimi kes ya da geri koy (Delete)">${cut ? 'Geri koy' : `Kes, ${length(Math.max(1, selected[1] - selected[0]))}`}<//>`;
}

function CutNote({ editor, player }) {
  const gone = useMemo(() => computed(() => { const e = editor.edit.value, t = player.time.value; return !player.playing.value && (isCut(e, t) || t < e.in - 0.05 || t > e.out + 0.05); }), [editor, player]);
  return gone.value ? html`<p class="cut-note">Bu bölüm videoda yok</p>` : null;
}

/** A click on the preview (not a drag) plays or pauses. */
function Tap({ onTap }) {
  const ref = useRef(), latest = useRef(onTap);
  latest.current = onTap;
  useEffect(() => {
    const box = ref.current.parentElement, press = () => latest.current();
    box.addEventListener('press', press);
    return () => box.removeEventListener('press', press);
  }, []);
  return html`<span ref=${ref} hidden></span>`;
}

// The preview censors words the same way the finished video does.
let beep = null;
function wakeBeep() {
  if (beep) { beep.context.resume(); return; }
  const context = new AudioContext(), tone = context.createOscillator(), gain = context.createGain();
  tone.frequency.value = 1000;
  gain.gain.value = 0;
  tone.connect(gain).connect(context.destination);
  tone.start();
  beep = { context, gain };
}
function quietBeep() { if (beep) beep.gain.gain.value = 0; }
function censor(editor, player, t) {
  const kind = editor.edit.value.audio.censor;
  const word = kind !== 'off' && editor.words.value.find((w) => t >= w.s - 0.03 && t <= w.e + 0.03 && editor.flagged.value.has(w.id));
  player.video.muted = Boolean(word);
  if (beep) beep.gain.gain.value = word && kind === 'bleep' && !player.video.paused ? 0.1 : 0;
}

const KEYS = [
  ['Boşluk', 'Oynat, durdur'], ['Sol ve sağ ok', '1 saniye geri, ileri'], [', ve .', 'Tek kare geri, ileri'], ['I ve O', 'Klibin başını ve sonunu buraya koy'],
  ['Delete', 'Seçimi videodan kes, kesiliyse geri koy'], ['Enter', 'Seçili kelimeyi düzelt'], ['Shift + tık', 'Seçimi o kelimeye kadar uzat'],
  ['Ctrl + Z', 'Geri al (Mac: ⌘Z)'], ['Ctrl + tekerlek', 'Matı yakınlaştır'], ['T', 'TikTok düğmelerini göster'],
];
const Shortcuts = ({ onClose }) => html`<${Dialog} title="Kısayollar" onClose=${onClose}><dl class="keys">${KEYS.map(([key, what]) => html`<dt key=${key}>${key}</dt><dd>${what}</dd>`)}</dl><//>`;
