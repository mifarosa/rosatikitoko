// "Paylaş": render the video and get it onto TikTok.
import { html, useEffect, useRef, useState } from '/vendor/preact.js';
import { attempt, copyNow, copyText, get, jobFor, listen, patch, post, toast } from '../api.js';
import { saved } from '../editor.js';
import { fileSize, length } from '../format.js';
import { Header, Qr } from '../shell.js';
import { app, links } from '../state.js';
import { Button, Icon, Progress } from '../ui.js';

const UPLOAD = 'https://www.tiktok.com/tiktokstudio/upload';

export function Share({ pid, cid }) {
  const base = `/api/projects/${pid}/clips/${cid}`;
  const [clip, setClip] = useState(null), [title, setTitle] = useState(''), [error, setError] = useState('');
  const [text, setText] = useState(null);
  const started = useRef(false);
  const load = () => saved().then(() => get(base)).then(setClip, (e) => setError(e.message));
  useEffect(() => {
    load();
    get(`/api/projects/${pid}`).then((p) => setTitle(p.source.title), () => {});
    return listen((kind, d) => { if (kind === 'reconnect' || (kind === 'clip' && d.clip === cid) || (kind === 'job' && d.clip === cid)) load(); });
  }, [base]);
  const job = jobFor('export', pid, cid), words = jobFor('transcribe', pid, cid);
  const done = clip?.exports.find((e) => e.current);
  const make = () => attempt(() => post(`${base}/export`));

  // Coming here means "make the video". Captions that are still being written are awaited first.
  const waiting = clip && clip.edit.captions.on && clip.words_state === 'running';
  useEffect(() => {
    if (!clip || clip.status !== 'ready' || started.current || waiting) return;
    started.current = true;
    if (!clip.exports.some((e) => e.current) && !job) make();
  }, [clip, waiting]);

  if (error) return html`<${Header} /><main class="blank"><p>${error}</p><a class="button plain" href=${links.home}>Ana sayfaya dön</a></main>`;
  if (!clip) return html`<${Header} title="" /><main class="blank" aria-busy="true"></main>`;
  if (clip.status !== 'ready') return html`<${Header} title=${title} /><main class="blank"><p>Bu kesit henüz hazır değil.</p><a class="button plain" href=${links.edit(pid, cid)}>Duruma bak</a></main>`;
  return html`<${Header} title=${title} />
    <main class="share">
      <section class="share-video">
        <div class="phone-frame">
          ${done ? html`<video key=${done.id} src=${`${base}/exports/${done.id}/file`} controls playsinline loop preload="metadata"></video>`
            : html`<div class="making">${job || waiting ? html`<${Progress} value=${job?.progress || (waiting && words?.progress) || 0} label=${job ? job.message || 'Video sırada bekliyor' : `Önce altyazı bitiyor. ${words?.message || ''}`} onCancel=${job && (() => post(`/api/jobs/${job.id}/cancel`))} />`
              : html`<p>Video henüz hazırlanmadı.</p><${Button} kind="primary" onClick=${make}>Videoyu hazırla<//>`}</div>`}
        </div>
        ${done && html`<p class="note">1080 × 1920, ${length(done.duration)}, ${fileSize(done.size)}</p>`}
      </section>
      <section class="share-side">
        <h1>${clip.name}</h1>
        <${PostText} base=${base} clip=${clip} text=${text ?? postText(clip.post)} setText=${setText} />
        ${done ? html`<${Ways} base=${base} item=${done} text=${text ?? postText(clip.post)} />` : html`<p class="note">Video hazır olunca buradan telefonuna gönderebilir ya da TikTok'a yükleyebilirsin.</p>`}
      </section>
    </main>`;
}

const postText = (post) => [post.caption.trim(), post.hashtags.map((t) => `#${t}`).join(' ')].filter(Boolean).join(' ');

function PostText({ base, clip, text, setText }) {
  const [busy, setBusy] = useState(false), waiting = useRef(null);
  // Hashtags stay part of the text, so what is stored is exactly what gets pasted.
  const store = () => {
    if (!waiting.current) return;
    clearTimeout(waiting.current.timer);
    const { value } = waiting.current;
    waiting.current = null;
    attempt(() => patch(base, { post: { caption: value, hashtags: [] } }));
  };
  const change = (value) => {
    setText(value);
    clearTimeout(waiting.current?.timer);
    waiting.current = { value, timer: setTimeout(store, 500) };
  };
  useEffect(() => store, [base]);
  const write = async () => {
    setBusy(true);
    const made = await attempt(() => post(`${base}/post`));
    setBusy(false);
    if (made) change(postText(made));
  };
  return html`<div class="post">
    <label for="post">Gönderi açıklaması</label>
    <textarea id="post" rows="4" maxlength="2200" placeholder="Açıklama ve #etiketler" value=${text} onInput=${(e) => change(e.target.value)} onBlur=${store}></textarea>
    <div class="group">
      <${Button} icon="copy" disabled=${!text.trim()} onClick=${async () => { if (await copyText(text)) toast('Açıklama kopyalandı.'); }}>Kopyala<//>
      ${app.value.settings.has_anthropic_key && clip.words.length > 0 && html`<${Button} busy=${busy} onClick=${write}>${busy ? 'Yazılıyor' : 'Claude yazsın'}<//>`}
    </div></div>`;
}

function Ways({ base, item, text }) {
  const file = `${base}/exports/${item.id}`, { local } = app.value, [code, setCode] = useState(null), [canSend, setCanSend] = useState(false);
  useEffect(() => {
    if (local && app.value.phone) get(`${file}/phone`).then(setCode, () => {});
    // The system share sheet (AirDrop and friends) needs a secure page, which localhost is.
    const probe = typeof File !== 'undefined' && new File([''], 'a.mp4', { type: 'video/mp4' });
    setCanSend(Boolean(probe && navigator.canShare?.({ files: [probe] })));
  }, [file]);
  const upload = async () => {
    const copied = text.trim() && copyNow(text);
    // Nothing may be awaited before this line: browsers only allow new tabs as a direct answer to the click.
    open(UPLOAD, '_blank', 'noopener');
    if (local) await attempt(() => post(`${file}/reveal`));
    toast(copied ? 'Açıklama kopyalandı. Videoyu açılan sayfaya sürükle, sonra açıklamayı yapıştır.' : 'Videoyu açılan TikTok sayfasına sürükle.');
  };
  const send = async () => {
    const blob = await (await fetch(`${file}/file`)).blob();
    try { await navigator.share({ files: [new File([blob], item.name, { type: 'video/mp4' })] }); } catch (e) { if (e.name !== 'AbortError') toast('Paylaşım penceresi açılamadı.', 'error'); }
  };
  if (!local) {
    return html`<div class="ways"><a class="button primary" href=${`${file}/file?download=true`} download=${item.name}><${Icon} name="download" /><span>Videoyu telefona kaydet</span></a>
      <p class="note">iPhone'da video Dosyalar'a iner. Paylaş simgesinden "Videoyu Kaydet"i seçince galeriye geçer. Sonra TikTok'ta + düğmesine basıp galeriden seç.</p></div>`;
  }
  return html`<div class="ways">
    ${code && html`<section class="way phone"><${Qr} svg=${code.qr} /><div><h2>Telefondan paylaş</h2><p>Telefonunla bu kodu okut. Video ve açıklama telefonunda açılır, galeriye kaydedip TikTok'ta paylaşırsın.</p>
      <small>Telefon aynı Wi-Fi ağında olmalı.</small></div></section>`}
    <section class="way"><div><h2>Bilgisayardan yükle</h2><p>TikTok'un yükleme sayfası açılır, videonun klasörü yanında gelir.</p></div><${Button} kind="primary" onClick=${upload}>TikTok'u aç<//></section>
    <section class="way"><div><h2>Dosya</h2><p class="file">${item.name}</p></div><div class="group">
      ${canSend && html`<${Button} icon="share" onClick=${send}>Gönder<//>`}
      <${Button} icon="folder" onClick=${() => attempt(() => post(`${file}/reveal`))}>Klasörde göster<//></div></section>
  </div>`;
}
