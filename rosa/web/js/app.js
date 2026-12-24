import { html, render, useEffect } from '/vendor/preact.js';
import { connect, listen } from './api.js';
import { Dialogs, Toasts } from './shell.js';
import { app, loadFonts, refresh, route } from './state.js';
import { Edit } from './views/edit.js';
import { Find } from './views/find.js';
import { Home } from './views/home.js';
import { Share } from './views/share.js';

function App() {
  const { page, pid, cid } = route.value;
  useEffect(() => { scrollTo(0, 0); }, [page, pid, cid]);
  const view = {
    home: () => html`<${Home} />`,
    find: () => html`<${Find} key=${pid} pid=${pid} />`,
    edit: () => html`<${Edit} key=${cid} pid=${pid} cid=${cid} />`,
    share: () => html`<${Share} key=${cid} pid=${pid} cid=${cid} />`,
  }[page]();
  return html`${view}<${Dialogs} /><${Toasts} />`;
}

const root = document.getElementById('app');
try {
  await refresh();
  loadFonts();
  connect();
  listen((kind) => { if (kind === 'reconnect' || kind === 'settings') refresh().catch(() => {}); });
  render(html`<${App} />`, root);
} catch (error) {
  root.textContent = `Rosa Tikitoko açılamadı. ${error.message}`;
}
