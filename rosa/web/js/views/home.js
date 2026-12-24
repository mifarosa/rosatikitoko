// Start page: paste a link, pick a file or continue earlier work.
import { html, useEffect, useRef, useState } from '/vendor/preact.js';
import { attempt, get, listen, post, remove, toast, upload } from '../api.js';
import { ago, fileSize, length } from '../format.js';
import { Header } from '../shell.js';
import { app, go, links } from '../state.js';
import { Button, ConfirmButton, Icon, Progress } from '../ui.js';

const looksLikeLink = (text) => /^https?:\/\/\S+\.\S+$/i.test(text.trim()) || /^(www\.)?(youtube\.com|youtu\.be|kick\.com|twitch\.tv)\/\S+$/i.test(text.trim());

export function Home() {
  const [projects, setProjects] = useState(null);
  const [nearby, setNearby] = useState([]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(null); // { label, progress }
  const [over, setOver] = useState(false);
  const input = useRef(), files = useRef(), working = useRef(false);

  const load = () => attempt(async () => setProjects(await get('/api/projects')));
  useEffect(() => {
    load();
    get('/api/nearby').then(setNearby, () => {});
    return listen((kind) => { if (kind === 'project' || kind === 'reconnect') load(); });
  }, []);

  /** Run one opening action at a time and continue to the video when it succeeds. */
  const open = async (label, work) => {
    if (working.current) return;
    working.current = true;
    setBusy({ label, progress: 0 });
    const project = await attempt(work);
    working.current = false;
    setBusy(null);
    if (project) go(links.find(project.id));
  };
  const openText = (value) => {
    const wanted = value.trim();
    if (!wanted) { input.current?.focus(); return; }
    open(looksLikeLink(wanted) ? 'Video bilgileri alınıyor' : 'Video açılıyor', () => post('/api/projects', { input: /^(www\.|youtu|kick\.|twitch\.)/i.test(wanted) ? `https://${wanted}` : wanted }));
  };
  const openFile = (file) => {
    // A file that already sits in a known folder is used in place instead of being copied.
    const known = app.value.local && nearby.find((n) => n.file === file.name && n.size === file.size);
    if (known) return open('Video açılıyor', () => post(`/api/nearby/${known.ref}/open`));
    return open('Video aktarılıyor', () => upload(file, (progress) => setBusy({ label: progress < 1 ? 'Video aktarılıyor' : 'Video inceleniyor', progress })));
  };
  const pick = () => (app.value.local && app.value.can_pick ? open('Açılan pencereden videonu seç', () => post('/api/pick')) : files.current.click());

  useEffect(() => {
    const paste = (e) => {
      const data = e.clipboardData;
      if (data.files.length) { openFile(data.files[0]); return; }
      const value = data.getData('text');
      if (e.target !== input.current && e.target.matches?.('input, textarea')) return;
      if (looksLikeLink(value)) { e.preventDefault(); setText(value.trim()); openText(value); }
    };
    const drag = (e) => { if ([...e.dataTransfer.types].some((t) => t === 'Files' || t === 'text/uri-list')) { e.preventDefault(); setOver(true); } };
    const leave = (e) => { if (!e.relatedTarget) setOver(false); };
    const drop = (e) => {
      e.preventDefault();
      setOver(false);
      if (e.dataTransfer.files.length) openFile(e.dataTransfer.files[0]);
      else { const url = e.dataTransfer.getData('text/uri-list').split('\n')[0]; if (url) { setText(url); openText(url); } }
    };
    const all = { paste, dragover: drag, dragleave: leave, drop };
    for (const [kind, fn] of Object.entries(all)) addEventListener(kind, fn);
    return () => { for (const [kind, fn] of Object.entries(all)) removeEventListener(kind, fn); };
  });

  const cover = projects?.find((p) => p.source.kind === 'file' || p.source.thumbnail);
  return html`<div class="home">
    <${Header} />
    <main>
      <section class=${`hero ${over ? 'is-over' : ''}`}>
        <div class="hero-copy">
          <h1>Hangi videodan kesiyoruz?</h1>
          <form class="open" onSubmit=${(e) => { e.preventDefault(); openText(text); }}>
            <input ref=${input} type="text" inputmode="url" autocomplete="off" spellcheck=${false} aria-label="Video linki"
              placeholder="YouTube, Kick ya da Twitch linkini yapıştır" value=${text} onInput=${(e) => setText(e.target.value)} disabled=${Boolean(busy)} />
            <${Button} kind="primary" type="submit" busy=${Boolean(busy)}>Videoyu aç<//>
          </form>
          ${busy ? html`<${Progress} value=${busy.progress} label=${busy.label} />` : html`<p class="hero-other">
            <button type="button" class="link" onClick=${pick}>${app.value.local ? 'Bilgisayardan seç' : 'Telefondan seç'}</button>
            ${app.value.local ? ' ya da videoyu bu sayfaya sürükle.' : ''}</p>`}
          <input ref=${files} type="file" hidden accept="video/*,.mkv,.flv,.ts" onChange=${(e) => { if (e.target.files[0]) openFile(e.target.files[0]); e.target.value = ''; }} />
        </div>
        <${Cutter} open=${over} moving=${Boolean(busy)} image=${cover && `/api/projects/${cover.id}/thumb`} />
      </section>
      ${app.value.local && nearby.length > 0 && html`<section class="shelf">
        <h2>Son indirdiğin videolar</h2>
        <ul class="reel">${nearby.map((n) => html`<li key=${n.ref}><button type="button" disabled=${Boolean(busy)} onClick=${() => open('Video açılıyor', () => post(`/api/nearby/${n.ref}/open`))}>
          <${Thumb} src=${`/api/nearby/${n.ref}/thumb`} /><b>${n.name}</b><small>${n.folder}, ${fileSize(n.size)}, ${ago(n.modified)}</small></button></li>`)}</ul>
      </section>`}
      <section class="shelf">
        <h2>Videoların</h2>
        ${projects === null ? null : projects.length ? html`<ul class="projects">${projects.map((p) => html`<${ProjectRow} key=${p.id} project=${p} />`)}</ul>`
          : html`<p class="empty">Açtığın videolar ve onlardan kestiğin klipler burada durur. Linki kopyaladıysan bu sayfada Ctrl+V (Mac'te ⌘V) yapman yeterli.</p>`}
      </section>
    </main>
  </div>`;
}

/** The app in one picture: a wide video, two blades and the vertical cut between them. */
function Cutter({ open, moving, image }) {
  const [ready, setReady] = useState(false);
  useEffect(() => { const timer = setTimeout(() => setReady(true), 350); return () => clearTimeout(timer); }, []);
  return html`<div class=${`cutter ${ready && !open ? 'is-cut' : ''} ${moving ? 'is-moving' : ''}`} aria-hidden="true">
    ${image && html`<img src=${image} alt="" onError=${(e) => e.target.remove()} />`}
    <div class="cutter-off left"></div><div class="cutter-off right"></div>
    <div class="cutter-window"><i></i><p>BURAYI <em>KES</em></p><i></i></div>
  </div>`;
}

function Thumb({ src, tall = false }) {
  const [broken, setBroken] = useState(null); // The address that failed, so a new one gets its own chance.
  return html`<span class=${`thumb ${tall ? 'tall' : ''}`}>${src && src !== broken && html`<img src=${src} alt="" loading="lazy" onError=${() => setBroken(src)} />`}</span>`;
}

function ProjectRow({ project }) {
  const { source, clips } = project;
  return html`<li class="project">
    <a class="project-main" href=${links.find(project.id)}>
      <${Thumb} src=${`/api/projects/${project.id}/thumb`} />
      <span><b>${source.title}</b><small>${[source.uploader || source.site || 'Bilgisayardan', length(source.duration), ago(project.touched)].filter(Boolean).join(', ')}</small></span>
    </a>
    <div class="project-clips">
      ${clips.map((c) => html`<a key=${c.id} class="clip-chip" href=${links.edit(project.id, c.id)} title=${c.name}>
        <${Thumb} tall src=${c.status === 'ready' ? `/api/projects/${project.id}/clips/${c.id}/thumb` : null} />
        <small>${c.status === 'preparing' ? 'Hazırlanıyor' : c.status === 'failed' ? 'Alınamadı' : length(c.length)}</small></a>`)}
      <a class="clip-chip new" href=${links.find(project.id)}><span class="thumb tall"><${Icon} name="plus" /></span><small>Yeni klip</small></a>
    </div>
    <${ConfirmButton} kind="quiet" icon="trash" label="Videoyu listeden sil" ask="Klipleriyle birlikte sil"
      onConfirm=${() => attempt(async () => { await remove(`/api/projects/${project.id}`); toast('Silindi. Dışa aktardığın videolar klasörde duruyor.'); })} />
  </li>`;
}
export { Thumb };
