// Talks to the local server and keeps jobs in sync through server-sent events.
import { signal } from '/vendor/preact.js';

export const jobs = signal({});
export const toasts = signal([]);
export const online = signal(true);
const listeners = new Set();

export async function call(method, url, body) {
  let reply;
  try {
    reply = await fetch(url, {
      method,
      headers: body === undefined || body instanceof Blob ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error('Rosa Tikitoko kapalı görünüyor. Bilgisayarda yeniden başlat.');
  }
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    const detail = data?.detail;
    // Validation errors arrive as a list; show the first readable message.
    throw new Error(typeof detail === 'string' ? detail : detail?.[0]?.msg?.replace('Value error, ', '') || 'İşlem tamamlanamadı.');
  }
  return data;
}

export const get = (url) => call('GET', url);
export const post = (url, body) => call('POST', url, body);
export const patch = (url, body) => call('PATCH', url, body);
export const put = (url, body) => call('PUT', url, body);
export const remove = (url) => call('DELETE', url);

let toastId = 0;
export function toast(text, kind = 'info', action = null) {
  const id = ++toastId;
  toasts.value = [...toasts.value.slice(-2), { id, text, kind, action }];
  setTimeout(() => dismiss(id), kind === 'error' ? 9000 : 4500);
}
export function dismiss(id) { toasts.value = toasts.value.filter((t) => t.id !== id); }

/** Run an action and show its error to the user. Returns undefined on failure. */
export async function attempt(work) {
  try { return await work(); } catch (error) { toast(error.message, 'error'); }
}

/** Upload with progress; fetch cannot report upload progress. */
export function upload(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/upload?name=${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* handled below */ }
      if (xhr.status === 200) resolve(data);
      else reject(new Error(data?.detail || 'Video yüklenemedi.'));
    };
    xhr.onerror = () => reject(new Error('Yükleme yarıda kesildi. Tekrar dene.'));
    xhr.send(file);
  });
}

/** Subscribe to "project", "clip", "job" and "reconnect" events. Returns an unsubscribe function. */
export function listen(fn) { listeners.add(fn); return () => listeners.delete(fn); }
const emit = (kind, data) => listeners.forEach((fn) => fn(kind, data));

const ENDED = new Set(['done', 'failed', 'cancelled']);
export function applyJob(job) {
  const next = { ...jobs.value };
  if (ENDED.has(job.state)) delete next[job.id]; else next[job.id] = job;
  jobs.value = next;
}

export function connect() {
  const source = new EventSource('/api/events');
  let dropped = false;
  source.onopen = () => { online.value = true; if (dropped) emit('reconnect', {}); dropped = false; };
  source.onerror = () => { dropped = true; online.value = false; };
  source.addEventListener('job', (e) => {
    const job = JSON.parse(e.data);
    applyJob(job);
    if (job.state === 'failed') toast(job.message, 'error');
    emit('job', job);
  });
  for (const kind of ['project', 'clip']) source.addEventListener(kind, (e) => emit(kind, JSON.parse(e.data)));
}

export const jobFor = (kind, project, clip = null) =>
  Object.values(jobs.value).find((j) => j.kind === kind && j.project === project && j.clip === clip);

/** Clipboard access needs HTTPS, which phones on the local network do not have; fall back to a hidden field. */
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { return copyNow(text); }
}

/** Copies before returning, for clicks that also open another tab and lose the focus. */
export function copyNow(text) {
  const area = document.createElement('textarea');
  area.value = text;
  area.style.cssText = 'position:fixed;top:0;opacity:0';
  document.body.append(area);
  area.select();
  const ok = document.execCommand('copy');
  area.remove();
  return ok;
}
