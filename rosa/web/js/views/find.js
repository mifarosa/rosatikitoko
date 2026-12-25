// "Bul": watch the source, find the moment and mark where the clip starts and ends.
import { effect, html, signal, useEffect, useMemo, useRef, useState } from '/vendor/preact.js';
import { attempt, copyText, get, jobFor, listen, post, put, remove, toast } from '../api.js';
import { clamp, clock, fileSize, length, parseClock, searchable } from '../format.js';
import { Levels, Overview, VideoMat } from '../mat.js';
import { Player } from '../player.js';
import { Header } from '../shell.js';
import { app, dialog, go, links } from '../state.js';
import { Button, ConfirmButton, Icon, Progress, Tabs, useShortcuts } from '../ui.js';
import { Thumb } from './home.js';

const DEFAULT_LENGTH = 30;
const SHORT = 90; // A video of at most this many seconds is probably a finished clip, so all of it starts out selected.
const LONGEST = 900;
const CLOSE_LOOK = 420; // Seconds in view below which the skipped sound of a long broadcast is worth fetching.

export function Find({ pid }) {
  const [project, setProject] = useState(null);
  const [missing, setMissing] = useState('');
  const load = () => get(`/api/projects/${pid}`).then(setProject, (e) => setMissing(e.message));
  useEffect(() => {
    load();
    return listen((kind, data) => {
      if (kind === 'reconnect' || (kind === 'project' && data.id === pid) || (kind === 'clip' && data.project === pid)) load();
    });
  }, [pid]);
  if (missing) return html`<${Header} /><main class="blank"><p>${missing}</p><a class="button plain" href=${links.home}>Ana sayfaya dön</a></main>`;
  if (!project) return html`<${Header} title="" /><main class="blank" aria-busy="true"></main>`;
  return html`<${Finder} key=${pid} project=${project} />`;
}

function Finder({ project }) {
  const pid = project.id, { source } = project, total = source.duration, brief = total <= SHORT;
  const s = useMemo(() => {
    const first = !brief && project.moments?.[0];
    return { a: signal(first?.s ?? 0), b: signal(first?.e ?? Math.min(brief ? SHORT : DEFAULT_LENGTH, total)), levels: signal(null), words: signal([]), until: null, touched: false };
  }, []);
  const [player, setPlayer] = useState(null);
  const [tab, setTab] = useState('anlar');
  const [stuck, setStuck] = useState(''); // Why the last scan failed.
  const video = useRef(), big = useRef(), small = useRef(), mats = useRef([]), closer = useRef();
  const scanning = jobFor('scan', pid);

  // Player.
  useEffect(() => {
    const p = new Player(video.current);
    p.onTick = (t) => {
      mats.current[0]?.follow(t);
      if (s.until !== null && t >= s.until) { p.pause(); s.until = null; }
    };
    p.project(pid).then(() => p.seek(s.a.value)).catch((e) => { p.failed.value = e.message; });
    setPlayer(p);
    return () => p.close();
  }, []);

  const scan = () => { setStuck(''); attempt(() => post(`/api/projects/${pid}/scan`)); };
  useEffect(() => listen((kind, job) => { if (kind === 'job' && job.kind === 'scan' && job.project === pid && job.state === 'failed') setStuck(job.message); }), []);
  // Loudness and captions arrive when the first scan ends.
  useEffect(() => {
    get(`/api/projects/${pid}/levels`).then((r) => { s.levels.value = Levels.decode(r); closer.current?.(); }, () => {});
    if (project.has_words) get(`/api/projects/${pid}/words`).then((w) => { s.words.value = w; }, () => {});
    if (!project.scanned && !scanning) scan();
  }, [project.scanned, project.has_words]);
  useEffect(() => {
    const first = project.moments?.[0];
    if (first && !brief && !s.touched) { choose(first.s, first.e, false); s.touched = false; player?.seek(first.s); }
  }, [project.moments?.length]);

  const model = useRef();
  model.current = { heat: source.heatmap, moments: project.moments || [], clips: project.clips };
  useEffect(() => {
    if (!player) return;
    const read = () => ({ a: s.a.value, b: s.b.value, time: player.time.value, levels: s.levels.value, ...model.current });
    const main = new VideoMat(big.current, total, read, {
      seek: (t) => { s.until = null; player.seek(t); },
      mark: (side, t) => { if (side === 'in') set(t, s.b.value); else set(s.a.value, t); player.seek(side === 'in' ? s.a.value : s.b.value); },
      range: (a, b) => set(a, Math.max(b, a + 1)),
      done: (what) => { if (what !== 'out') player.seek(s.a.value); },
    });
    const strip = new Overview(small.current, total, main, read, { seek: (t) => player.seek(t) });
    mats.current = [main, strip];
    // The scan only samples a long broadcast, so listen to the rest of it wherever the mat is zoomed in.
    let timer, busy = false, seen = '';
    closer.current = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const from = Math.max(0, Math.floor(main.start)), to = Math.min(total, Math.ceil(main.start + main.width / main.scale)), view = `${from}-${to}`;
        if (busy || main.closed || view === seen || !s.levels.value?.partial || to - from > CLOSE_LOOK) return;
        busy = true;
        seen = view;
        const better = await get(`/api/projects/${pid}/levels?start=${from}&end=${to}`).catch(() => null); // Without it the rough picture stays.
        if (better) s.levels.value = s.levels.value.patch(better);
        busy = false;
        closer.current();
      }, 400);
    };
    main.watchers.push(() => closer.current());
    main.frame(s.a.value, s.b.value, 1.2);
    const stop = effect(() => { read(); main.redraw(); strip.redraw(); });
    return () => { stop(); clearTimeout(timer); main.close(); strip.close(); };
  }, [player]);
  useEffect(() => mats.current.forEach((m) => m.redraw()));

  /** Keep the selection valid: at least one second, at most fifteen minutes, inside the video. */
  function set(a, b) {
    s.touched = true;
    a = clamp(a, 0, total - 1);
    b = clamp(b, a + 1, Math.min(total, a + LONGEST));
    s.a.value = Math.round(a * 100) / 100;
    s.b.value = Math.round(b * 100) / 100;
  }
  function choose(a, b, play = true) {
    set(a, b);
    mats.current[0]?.frame(s.a.value, s.b.value, 0.6);
    if (play && player) { player.seek(s.a.value); player.play(); }
  }
  const markIn = () => { const t = player.time.value; set(t, s.b.value > t + 1 ? s.b.value : t + DEFAULT_LENGTH); };
  const markOut = () => { const t = player.time.value; set(s.a.value < t - 1 ? s.a.value : Math.max(0, t - DEFAULT_LENGTH), t); };
  const watch = () => { player.seek(s.a.value); s.until = s.b.value; player.play(); };
  const step = (by) => { s.until = null; player.seek(player.time.value + by); mats.current[0]?.follow(player.time.value + by); };

  const cut = async (stay, moment = null) => {
    const a = moment?.s ?? s.a.value, b = moment?.e ?? s.b.value;
    const clip = await attempt(() => put(`/api/projects/${pid}/clips`, { start: a, end: b, title: moment?.title || '' }));
    if (!clip) return;
    if (stay) { setTab('klipler'); toast('Kesit hazırlanıyor. Sen aramaya devam edebilirsin.'); } else go(links.edit(pid, clip.id));
  };

  useShortcuts({
    ' ': () => player?.toggle(), i: markIn, o: markOut, Enter: () => cut(false), 'shift+Enter': () => cut(true), p: watch,
    ArrowLeft: () => step(-5), ArrowRight: () => step(5), 'shift+ArrowLeft': () => step(-60), 'shift+ArrowRight': () => step(60),
    ',': () => step(-0.2), '.': () => step(0.2),
  });

  const clips = project.clips;
  return html`<div class=${total >= 3600 ? 'find hours' : 'find'}>
    <${Header} title=${source.title} />
    <main class="find-main">
      <section class="well" aria-label="Video">
        <video ref=${video} playsinline preload="auto" onClick=${() => { s.until = null; player?.toggle(); }}></video>
        ${player && html`<${PlayerState} player=${player} />`}
      </section>
      <aside class="side">
        <${Tabs} label="Video paneli" value=${tab} onChange=${setTab} tabs=${[['anlar', 'Öneriler'], ['konusma', 'Konuşma'], ['klipler', 'Klipler', clips.length || '']]} />
        <div class="side-body" role="tabpanel">
          ${tab === 'anlar' && html`<${Moments} project=${project} s=${s} choose=${choose} cut=${cut} scanning=${scanning} stuck=${stuck} scan=${scan} />`}
          ${tab === 'konusma' && html`<${Speech} project=${project} s=${s} player=${player} set=${set} />`}
          ${tab === 'klipler' && html`<${Clips} project=${project} />`}
        </div>
      </aside>
      <section class="dock" aria-label="Zaman çizelgesi">
        <div class="transport">
          <div class="group">
            <${Button} kind="quiet" icon="back5" label="5 saniye geri (sol ok)" onClick=${() => step(-5)} />
            ${player && html`<${PlayButton} player=${player} />`}
            <${Button} kind="quiet" icon="next5" label="5 saniye ileri (sağ ok)" onClick=${() => step(5)} />
            ${player && html`<${Clock} player=${player} total=${total} />`}
            <${Speed} video=${video} />
          </div>
          <div class="group marks">
            <${Button} onClick=${markIn} label="Başlangıcı buraya koy (I)">Buradan başla<//>
            <${Mark} label="Başlangıç" value=${s.a} onChange=${(t) => { set(t, Math.max(s.b.value, t + 1)); player.seek(t); }} />
            <${Mark} label="Bitiş" value=${s.b} onChange=${(t) => set(s.a.value, t)} />
            <${Button} onClick=${markOut} label="Bitişi buraya koy (O)">Burada bitir<//>
          </div>
          <div class="group end">
            <${Span} s=${s} />
            <${Button} kind="quiet" onClick=${watch} label="Seçimi izle (P)">Seçimi izle<//>
            <${Button} onClick=${() => cut(true)} label="Kesip bu sayfada kal (Shift+Enter)">Kes, burada kal<//>
            <${Button} kind="primary" icon="scissors" onClick=${() => cut(false)} label="Kesip düzenlemeye geç (Enter)">Kes ve düzenle<//>
          </div>
        </div>
        <canvas ref=${big} class="mat big" aria-hidden="true"></canvas>
        <canvas ref=${small} class="mat strip" aria-hidden="true"></canvas>
      </section>
    </main>
  </div>`;
}

export function PlayerState({ player }) {
  if (player.failed.value) {
    return html`<div class="well-note" role="alert"><p>${player.failed.value}</p>
      ${player.retry && html`<button type="button" class="link" onClick=${player.retry}>Tekrar dene</button>`}</div>`;
  }
  if (player.waiting.value) return html`<p class="well-note waiting" role="status">Video yükleniyor</p>`;
  return null;
}

export const PlayButton = ({ player }) => html`<${Button} kind="solid" class="play" icon=${player.playing.value ? 'pause' : 'play'}
  label=${player.playing.value ? 'Durdur (boşluk)' : 'Oynat (boşluk)'} onClick=${() => player.toggle()} />`;

const Clock = ({ player, total }) => html`<span class="clock"><b>${clock(player.time.value, true)}</b> / ${clock(total)}</span>`;

function Speed({ video }) {
  const [rate, setRate] = useState(1);
  const next = () => { const to = { 1: 1.5, 1.5: 2, 2: 1 }[rate]; video.current.playbackRate = to; setRate(to); };
  return html`<${Button} kind="quiet" onClick=${next} label="İzleme hızı">${rate.toLocaleString('tr')}×<//>`;
}

const Span = ({ s }) => html`<span class="span" title="Seçimin uzunluğu">${length(s.b.value - s.a.value)}</span>`;

/** Editable time. Accepts 1:02:05, 62:05 or 45.5; arrow keys nudge it. */
function Mark({ label, value, onChange }) {
  const [draft, setDraft] = useState(null);
  const commit = () => { const t = draft === null ? null : parseClock(draft); setDraft(null); if (t !== null) onChange(t); };
  return html`<input class="time" type="text" aria-label=${label} title=${`${label}: yaz ya da yukarı ve aşağı okla kaydır`} value=${draft ?? clock(value.value, true)} inputmode="decimal"
    onInput=${(e) => setDraft(e.target.value)} onBlur=${commit} onFocus=${(e) => e.target.select()}
    onKeyDown=${(e) => {
      if (e.key === 'Enter') { e.preventDefault(); commit(); e.target.blur(); }
      if (e.key === 'Escape') { setDraft(null); e.target.blur(); }
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); setDraft(null); onChange(value.value + (e.key === 'ArrowUp' ? 0.2 : -0.2)); }
    }} />`;
}

/** First words spoken in a range, so a suggestion can be recognised without playing it. */
function quote(words, a, b) {
  const said = words.filter((w) => w.s >= a - 0.2 && w.e <= b + 0.2).slice(0, 16).map((w) => w.w).join(' ');
  return said && `${said}…`;
}

function Moments({ project, s, choose, cut, scanning, stuck, scan }) {
  const pid = project.id, moments = project.moments || [], asking = jobFor('moments', pid), ready = app.value.claude_ready;
  const words = s.words.value;
  const askClaude = () => {
    if (!ready) { dialog.value = 'settings'; toast('Önce Claude API anahtarını ekle.'); return; }
    attempt(() => post(`/api/projects/${pid}/moments`));
  };
  return html`${scanning && html`<${Progress} value=${scanning.progress} label=${scanning.message || 'Video taranıyor'} />`}
    ${stuck && !scanning && html`<div class="empty"><p>${stuck}</p><${Button} onClick=${scan}>Sesi yeniden tara<//></div>`}
    ${asking && html`<${Progress} value=${0} label="Claude konuşmayı okuyor" onCancel=${() => post(`/api/jobs/${asking.id}/cancel`)} />`}
    ${!moments.length && !scanning && project.scanned && html`<p class="empty">${project.source.duration <= SHORT
      ? 'Bu video kısa, tamamı seçili. Kısaltmak istersen aşağıdaki sarı bıçakları sürükle.'
      : 'Öne çıkan bir an bulunamadı. Aşağıdaki matın üzerinde sürükleyerek kendin seçebilirsin.'}</p>`}
    <ol class="moments">${moments.map((m) => html`<li key=${`${m.by}${m.s}`} class=${s.a.value === m.s && s.b.value === m.e ? 'is-chosen' : ''}>
      <button type="button" class="moment" onClick=${() => choose(m.s, m.e)}>
        <b>${clock(m.s)}</b><span>${m.title || m.why}<small>${m.title ? m.why : quote(words, m.s, m.e)}</small></span><i>${length(m.e - m.s)}</i>
      </button>
      <${Button} kind="quiet" icon="scissors" label="Bu anı kes" onClick=${() => cut(true, m)} />
    </li>`)}</ol>
    ${project.has_words && !asking && html`<div class="side-extra">
      <${Button} onClick=${askClaude}>En iyi anları Claude seçsin<//>
      ${!ready && html`<p class="note">Anahtarın yoksa <button type="button" class="link" onClick=${() => attempt(async () => {
        const { text } = await get(`/api/projects/${pid}/prompt`);
        if (await copyText(text)) toast('Hazır soru kopyalandı. Kullandığın yapay zekâ sohbetine yapıştır.');
      })}>hazır soruyu kopyala</button> ve kullandığın sohbete yapıştır.</p>`}
    </div>`}`;
}

function Speech({ project, s, player, set }) {
  const pid = project.id, [query, setQuery] = useState(''), words = s.words.value, job = jobFor('transcribe_source', pid);
  const lines = useMemo(() => {
    const out = [];
    let line = null;
    for (const w of words) {
      if (!line || w.s - line.e > 0.8 || w.s - line.s > 7) { line = { s: w.s, e: w.e, text: w.w }; out.push(line); } else { line.text += ` ${w.w}`; line.e = w.e; }
    }
    for (const l of out) l.key = searchable(l.text);
    return out;
  }, [words]);
  if (job) return html`<${Progress} value=${job.progress} label=${job.message || job.label} onCancel=${() => post(`/api/jobs/${job.id}/cancel`)} />`;
  if (!words.length) {
    return html`<div class="empty"><p>Bu videonun hazır altyazısı yok. Konuşmayı yazıya dökersen istediğin sözü arayıp o ana gidebilirsin.</p>
      <${Button} onClick=${() => attempt(() => post(`/api/projects/${pid}/transcribe`))}>Konuşmayı yazıya dök<//>
      <p class="note">${length(project.source.duration)} video için bilgisayarına göre uzun sürebilir${project.source.sound_bytes > 5e7 ? `, önce yaklaşık ${fileSize(project.source.sound_bytes)} ses iner` : ''}. Klip kesmek için gerekli değil.</p></div>`;
  }
  const wanted = searchable(query.trim()), found = wanted ? lines.filter((l) => l.key.includes(wanted)) : lines;
  return html`<div class="search"><${Icon} name="search" /><input type="search" placeholder="Konuşmada ara" aria-label="Konuşmada ara" value=${query} onInput=${(e) => setQuery(e.target.value)} /></div>
    ${wanted && html`<p class="note">${found.length ? `${found.length} yerde geçiyor` : 'Bu söz geçmiyor.'}</p>`}
    <ol class="lines">${found.slice(0, 1500).map((l) => html`<li key=${l.s}><button type="button" onClick=${() => { player.seek(l.s - 0.2); player.play(); }} onDblClick=${() => set(l.s - 0.2, Math.max(s.b.value, l.s + DEFAULT_LENGTH))}>
      <b>${clock(l.s)}</b><span>${l.text}</span></button></li>`)}</ol>`;
}

function Clips({ project }) {
  if (!project.clips.length) return html`<p class="empty">Bu videodan henüz klip kesmedin. Başlangıcı ve bitişi işaretleyip "Kes ve düzenle"ye bas.</p>`;
  return html`<ul class="clips">${[...project.clips].reverse().map((c) => {
    const base = `/api/projects/${project.id}/clips/${c.id}`, job = jobFor('section', project.id, c.id);
    return html`<li key=${c.id}>
      <a href=${links.edit(project.id, c.id)}><${Thumb} tall src=${c.status === 'ready' ? `${base}/thumb` : null} />
        <span><b>${c.name}</b><small>${clock(c.start)}, ${length(c.end - c.start)}</small>
          ${c.status === 'preparing' && html`<${Progress} value=${job?.progress || 0} label="Hazırlanıyor" />`}
          ${c.status === 'failed' && html`<small class="bad">${c.error}</small>`}
          ${c.status === 'ready' && html`<small>${c.exports.length ? 'Dışa aktarıldı' : 'Düzenlenmeyi bekliyor'}</small>`}</span></a>
      <${ConfirmButton} kind="quiet" icon="trash" label="Klibi sil" ask="Sil" onConfirm=${() => attempt(() => remove(base))} />
    </li>`;
  })}</ul>`;
}
