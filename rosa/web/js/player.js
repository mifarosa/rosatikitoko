// Plays local files and live-relayed streams through one <video>, with smooth scrubbing.
import { signal } from '/vendor/preact.js';
import { get } from './api.js';

export class Player {
  constructor(video) {
    this.video = video;
    this.time = signal(0);
    this.playing = signal(false);
    this.waiting = signal(true);
    this.failed = signal('');
    this.pending = null;
    this.hls = null;
    this.retried = false;
    this.retry = null; // Loads a project's source again, for the button next to the error.
    this.onTick = null; // Called on every animation frame while playing.
    this.listeners = {
      play: () => { this.playing.value = true; this.tick(); },
      pause: () => { this.playing.value = false; this.time.value = video.currentTime; },
      seeked: () => this.settle(),
      timeupdate: () => { if (video.paused && this.pending === null) this.time.value = video.currentTime; },
      waiting: () => { this.waiting.value = true; },
      playing: () => { this.waiting.value = false; },
      canplay: () => { this.waiting.value = false; this.failed.value = ''; },
      error: () => { if (!this.retry && video.getAttribute('src')) this.failed.value = 'Video oynatılamadı.'; },
    };
    for (const [kind, fn] of Object.entries(this.listeners)) video.addEventListener(kind, fn);
  }

  file(url) {
    this.release();
    this.video.src = url;
  }

  /** Load a project's source. Stream addresses expire, so new ones are asked for once before giving up. */
  async project(pid, fresh = false) {
    this.release();
    this.waiting.value = true;
    this.failed.value = '';
    const reload = (renew) => {
      const at = this.time.value;
      this.project(pid, renew).then(() => this.seek(at)).catch((e) => { this.failed.value = e.message; });
    };
    this.retry = () => { this.retried = false; reload(false); }; // The addresses may be fine and the connection back.
    const { kind, url } = await get(`/api/projects/${pid}/play${fresh ? '?fresh=true' : ''}`);
    const again = async (address = url) => {
      if (!this.retried) { this.retried = true; reload(true); return; }
      // The server knows why the source failed, the video element does not.
      const reply = await fetch(address, { headers: { Range: 'bytes=0-0' } }).catch(() => null);
      const why = reply && !reply.ok && (await reply.json().catch(() => null))?.detail;
      if (!this.closed) this.failed.value = why || 'Önizleme açılamadı. Kaynak site izin vermiyor olabilir.';
    };
    if (kind === 'file') {
      this.video.addEventListener('error', () => again(), { once: true });
      this.video.src = url;
      return;
    }
    const { Hls } = await import('/vendor/hls.js');
    if (!Hls.isSupported()) { this.video.src = url; return; }
    this.hls = new Hls({ maxBufferLength: 20, maxMaxBufferLength: 40, backBufferLength: 30, fragLoadingMaxRetry: 2, manifestLoadingTimeOut: 30000, fragLoadingTimeOut: 60000 });
    this.hls.on(Hls.Events.ERROR, (_, data) => {
      if (!data.fatal) return;
      if (data.type === Hls.ErrorTypes.MEDIA_ERROR && !this.recovered) { this.recovered = true; this.hls.recoverMediaError(); } else again(data.frag?.url);
    });
    this.hls.loadSource(url);
    this.hls.attachMedia(this.video);
  }

  release() {
    this.hls?.destroy();
    this.hls = null;
    this.recovered = false;
  }

  /** Seeks requested while another seek is running collapse into the latest one. */
  seek(t) {
    const to = Math.max(0, Math.min(t, Number.isFinite(this.video.duration) ? this.video.duration : t));
    this.time.value = to;
    if (this.video.seeking) this.pending = to;
    else this.video.currentTime = to;
  }

  settle() {
    if (this.pending === null) return;
    const to = this.pending;
    this.pending = null;
    this.video.currentTime = to;
  }

  play() { return this.video.play().catch(() => {}); }
  pause() { this.video.pause(); }
  toggle() { if (this.video.paused) this.play(); else this.pause(); }

  tick = () => {
    if (this.video.paused || this.closed) return;
    if (!this.video.seeking) this.time.value = this.video.currentTime;
    this.onTick?.(this.video.currentTime);
    requestAnimationFrame(this.tick);
  };

  close() {
    this.closed = true;
    this.release();
    for (const [kind, fn] of Object.entries(this.listeners)) this.video.removeEventListener(kind, fn);
    this.video.pause();
    this.video.removeAttribute('src');
    this.video.load();
  }
}
