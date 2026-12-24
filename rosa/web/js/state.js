// App-wide state: settings, the current page and small helpers around them.
import { signal } from '/vendor/preact.js';
import { applyJob, get } from './api.js';

export const app = signal(null);
export const dialog = signal(null); // 'settings', 'phone' or null.

// Same limit as the phone layout in app.css.
const small = matchMedia('(max-width: 900px)');
export const narrow = signal(small.matches);
small.addEventListener('change', () => { narrow.value = small.matches; });

/** "#/v/<project>/k/<clip>/paylas" -> { page, pid, cid } */
function read() {
  const [, v, pid, k, cid, last] = location.hash.slice(1).split('/');
  if (v !== 'v' || !pid) return { page: 'home' };
  if (k !== 'k' || !cid) return { page: 'find', pid };
  return { page: last === 'paylas' ? 'share' : 'edit', pid, cid };
}

export const route = signal(read());
addEventListener('hashchange', () => { route.value = read(); });

export const links = {
  home: '#/',
  find: (pid) => `#/v/${pid}`,
  edit: (pid, cid) => `#/v/${pid}/k/${cid}`,
  share: (pid, cid) => `#/v/${pid}/k/${cid}/paylas`,
};
export const go = (hash) => { location.hash = hash; };

export async function refresh() {
  const state = await get('/api/state');
  app.value = state;
  state.jobs.forEach(applyJob);
}

/** Make the caption fonts available to the page, so style samples look like the real thing. */
export function loadFonts() {
  for (const [name, url] of Object.entries(app.value.fonts)) {
    const face = new FontFace(name, `url(${url})`);
    document.fonts.add(face);
    face.load().catch(() => {});
  }
}
