// Small text helpers shared by every view.

/** 3725.4 -> "1:02:05", or "1:02:05.4" with tenths. */
export function clock(seconds, tenths = false) {
  const t = Math.max(0, tenths ? Math.round(seconds * 10) / 10 : Math.floor(seconds));
  const h = Math.floor(t / 3600), m = Math.floor(t / 60) % 60, s = Math.floor(t % 60);
  const head = h ? `${h}:${String(m).padStart(2, '0')}` : String(m);
  return `${head}:${String(s).padStart(2, '0')}${tenths ? `.${Math.round((t % 1) * 10) % 10}` : ''}`;
}

/** Accepts "1:02:05", "62:05", "45.5" and returns seconds, or null. */
export function parseClock(text) {
  const parts = text.trim().replace(',', '.').split(':').map(Number);
  if (!text.trim() || parts.length > 3 || parts.some((n) => Number.isNaN(n) || n < 0)) return null;
  return parts.reduce((sum, n) => sum * 60 + n, 0);
}

export function length(seconds) {
  const s = Math.round(seconds);
  if (s < 60) return `${s} sn`;
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  if (h) return m ? `${h} sa ${m} dk` : `${h} sa`;
  return s % 60 ? `${m} dk ${s % 60} sn` : `${m} dk`;
}

export function fileSize(bytes) {
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (bytes >= 1000 && i < 3) { bytes /= 1000; i++; }
  return `${bytes.toLocaleString('tr-TR', { maximumFractionDigits: bytes < 10 && i ? 1 : 0 })} ${units[i]}`;
}

export function ago(epochSeconds) {
  const s = Date.now() / 1000 - epochSeconds;
  if (s < 90) return 'az önce';
  if (s < 5400) return `${Math.round(s / 60)} dk önce`;
  if (s < 86400) return `${Math.round(s / 3600)} saat önce`;
  if (s < 172800) return 'dün';
  return new Date(epochSeconds * 1000).toLocaleDateString('tr-TR', { day: 'numeric', month: 'long' });
}

/** The first video address inside pasted text. Share buttons often put a sentence around it. */
export function findLink(text) {
  const full = text.match(/https?:\/\/[^\s<>"']+\.[^\s<>"']+/i)?.[0];
  const known = full || text.match(/(?:^|\s)((?:[\w-]+\.)*(?:youtube\.com|youtu\.be|kick\.com|twitch\.tv)\/[^\s<>"']+)/i)?.[1];
  return known ? `${full ? '' : 'https://'}${known.replace(/[.,;!)\]]+$/, '')}` : null;
}

/** Languages offered in lists. Any other code a site reports is named by the browser. */
export const LANGUAGES = { tr: 'Türkçe', en: 'İngilizce', de: 'Almanca', fr: 'Fransızca', es: 'İspanyolca', ar: 'Arapça', az: 'Azerbaycanca', ru: 'Rusça', auto: 'Kendisi anlasın' };
export const languageName = (code) => LANGUAGES[code] || new Intl.DisplayNames(['tr'], { type: 'language' }).of(code);

export const clamp = (v, low, high) => Math.min(Math.max(v, low), high);

/** Case- and accent-insensitive form for searching Turkish speech. */
export function searchable(text) {
  return text.toLocaleLowerCase('tr').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/ı/g, 'i');
}
