// Header, notifications and dialogs shared by every page.
import { html, useEffect, useState } from '/vendor/preact.js';
import { attempt, copyText, dismiss, get, jobs, online, patch, post, toast, toasts } from './api.js';
import { fileSize } from './format.js';
import { app, dialog, links, refresh, route } from './state.js';
import { Button, Dialog, Icon } from './ui.js';

const Mark = () => html`<svg class="mark" viewBox="0 0 64 64" width="30" height="30" aria-hidden="true">
  <path fill="#f2a7b9" d="M0 0h64v64H0z" /><path d="M0 21.300h64M0 42.700h64M21.300 0v64M42.700 0v64" stroke="#ffe3ea" stroke-width="1.500" />
  <path d="M21 9h22v46H21z" /><path fill="#ffd21f" d="M14 6h7v52h-7zM43 6h7v52h-7z" /><path fill="#fff" d="M28.500 25.500v13l10.500-6.500z" /></svg>`;

/** onShare turns the last step into the page's main button, for pages that must save first. */
export function Header({ title, onShare }) {
  const { page, pid, cid } = route.value;
  const steps = [['find', 'Bul', pid && links.find(pid)], ['edit', 'Düzenle', cid && links.edit(pid, cid)], ['share', 'Paylaş', cid && links.share(pid, cid)]];
  return html`<header class="top">
    <a class="brand" href=${links.home} aria-label="Rosa Tikitoko, ana sayfa"><${Mark} /><b>Rosa Tikitoko</b></a>
    ${title && html`<p class="top-title" title=${title}>${title}</p>`}
    ${pid && html`<nav class="steps" aria-label="Adımlar">${steps.map(([key, text, href]) => (key === 'share' && onShare
      ? html`<${Button} key=${key} kind="primary" onClick=${onShare}>${text}<//>`
      : href ? html`<a key=${key} href=${href} aria-current=${page === key ? 'page' : undefined}>${text}</a>`
      : html`<span key=${key}>${text}</span>`))}</nav>`}
    <div class="top-actions">
      <${Busy} />
      ${app.value.local && html`<${Button} kind="quiet" icon="phone" label="Telefonda aç" onClick=${() => { dialog.value = 'phone'; }} />`}
      <${Button} kind="quiet" icon="sliders" label="Ayarlar" onClick=${() => { dialog.value = 'settings'; }} />
    </div>
  </header>`;
}

/** Background work that belongs to another page. */
function Busy() {
  const { pid, cid } = route.value;
  const other = Object.values(jobs.value).filter((j) => j.project !== pid || (cid && j.clip && j.clip !== cid));
  if (!other.length) return null;
  const share = other.reduce((sum, j) => sum + j.progress, 0) / other.length;
  return html`<span class="busy" title=${other.map((j) => j.label).join('\n')}>
    <i style=${`--done:${share * 360}deg`}></i>${other.length} iş sürüyor</span>`;
}

export function Toasts() {
  return html`<div class="toasts" aria-live="polite">
    ${!online.value && html`<div class="toast error">Uygulamayla bağlantı koptu. Bilgisayardaki Rosa Tikitoko penceresi açık mı?</div>`}
    ${toasts.value.map((t) => html`<div key=${t.id} class=${`toast ${t.kind}`} role=${t.kind === 'error' ? 'alert' : 'status'}>
      <span>${t.text}</span>
      ${t.action && html`<button type="button" onClick=${() => { t.action.run(); dismiss(t.id); }}>${t.action.label}</button>`}
      <button type="button" class="toast-close" aria-label="Kapat" onClick=${() => dismiss(t.id)}><${Icon} name="close" size=${16} /></button>
    </div>`)}
  </div>`;
}

export function Dialogs() {
  const close = () => { dialog.value = null; };
  if (dialog.value === 'phone') return html`<${PhoneDialog} onClose=${close} />`;
  if (dialog.value === 'settings') return html`<${SettingsDialog} onClose=${close} />`;
  return null;
}

/** QR image from our own server; inserted as an image so its markup never runs in the page. */
export const Qr = ({ svg }) => html`<img class="qr" alt="Telefon kamerasıyla okutulacak kare kod" src=${`data:image/svg+xml;utf8,${encodeURIComponent(svg)}`} />`;

function PhoneDialog({ onClose }) {
  const [link, setLink] = useState(null);
  useEffect(() => { get('/api/phone').then(setLink, (e) => { toast(e.message, 'error'); onClose(); }); }, []);
  return html`<${Dialog} title="Telefonda aç" onClose=${onClose}>
    <p>Telefonun bu bilgisayarla aynı Wi-Fi ağında olsun. Kamerayla kodu okut, uygulamanın tamamı telefonunda açılır.</p>
    ${link && html`<${Qr} svg=${link.qr} />
      <${Button} icon="copy" onClick=${async () => { if (await copyText(link.url)) toast('Bağlantı kopyalandı.'); }}>Bağlantıyı kopyala<//>
      <p class="note">Bağlantıda sana özel bir anahtar var, bu yüzden başkalarıyla paylaşma.</p>`}
  <//>`;
}

const LANGUAGES = { tr: 'Türkçe', en: 'İngilizce', de: 'Almanca', fr: 'Fransızca', es: 'İspanyolca', ar: 'Arapça', az: 'Azerbaycanca', ru: 'Rusça', auto: 'Kendisi anlasın' };
const BROWSERS = { '': 'Kullanma', chrome: 'Chrome', safari: 'Safari', firefox: 'Firefox', edge: 'Edge', brave: 'Brave', opera: 'Opera' };

function SettingsDialog({ onClose }) {
  const { settings, whisper, claude, claude_ready: ready, exports_dir: folder, version, local } = app.value;
  const save = (values) => attempt(async () => { await patch('/api/settings', values); await refresh(); });
  const [key, setKey] = useState('');
  const pick = (name, options) => html`<select id=${name} value=${settings[name]} onChange=${(e) => save({ [name]: name === 'max_height' ? Number(e.target.value) : e.target.value })}>
    ${Object.entries(options).map(([value, text]) => html`<option key=${value} value=${value} selected=${String(settings[name]) === value}>${text}</option>`)}</select>`;
  const models = Object.fromEntries(Object.entries(whisper).map(([name, m]) => [name, `${m.label}${m.installed ? '' : `, ${fileSize(m.mb * 1e6)} inecek`}`]));
  return html`<${Dialog} title="Ayarlar" onClose=${onClose}>
    <div class="settings">
      <label for="handle">Kullanıcı adın</label>
      <div><input id="handle" type="text" placeholder="@kullaniciadi" value=${settings.handle} onChange=${(e) => save({ handle: e.target.value })} />
        <small>Videonun altına eklemek istersen hazır gelir.</small></div>
      <label for="language">Videoların dili</label>
      <div>${pick('language', LANGUAGES)}</div>
      <label for="whisper_model">Altyazı modeli</label>
      <div>${pick('whisper_model', models)}
        <small>Altyazı bu bilgisayarda çıkarılır, videon hiçbir yere gönderilmez. Model yalnızca bir kez iner.</small></div>
      <label for="max_height">En yüksek kaynak kalitesi</label>
      <div>${pick('max_height', { 1080: '1080p', 1440: '1440p', 2160: '4K' })}
        <small>Görüntüyü çok yakınlaştırıyorsan yükselt. Kesitler daha uzun sürede hazırlanır.</small></div>
      <label for="cookies_browser">Üyelik gerektiren videolar</label>
      <div>${pick('cookies_browser', BROWSERS)}
        <small>Seçtiğin tarayıcıda açık olan hesabınla girer. Yalnızca site giriş isterse gerekir.</small></div>
      <label for="anthropic_api_key">Claude API anahtarı</label>
      <div>
        ${settings.has_anthropic_key
          ? html`<span class="saved"><${Icon} name="check" /> Kayıtlı <button type="button" class="link" onClick=${() => save({ anthropic_api_key: '' })}>Sil</button></span>${pick('claude_model', claude)}`
          : ready ? html`<span class="saved"><${Icon} name="check" /> Bu bilgisayardaki Claude girişin kullanılıyor</span>${pick('claude_model', claude)}`
          : html`<form onSubmit=${(e) => { e.preventDefault(); if (key.trim()) save({ anthropic_api_key: key }); }}>
              <input id="anthropic_api_key" type="password" autocomplete="off" placeholder="sk-ant-…" value=${key} onInput=${(e) => setKey(e.target.value)} />
              <${Button} type="submit" disabled=${!key.trim()}>Kaydet<//></form>`}
        <small>İsteğe bağlı. Uzun videoda en iyi anları seçmek ve paylaşım metnini yazmak için kullanılır. Yalnızca konuşmanın metni gönderilir, ücreti Claude hesabından düşer. Anahtarı <a href="https://platform.claude.com" target="_blank" rel="noopener">platform.claude.com</a> adresinden alırsın.</small></div>
    </div>
    <p class="note">Hazır videolar ${local ? html`<b>${folder}</b> klasörüne` : 'bilgisayardaki klipler klasörüne'} kaydedilir. Sürüm ${version}</p>
  <//>`;
}

export const openPicker = () => post('/api/pick');
