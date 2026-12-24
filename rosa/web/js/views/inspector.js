// Settings of the clip: framing, caption style, texts and sound.
import { effect, html, useEffect, useRef, useState } from '/vendor/preact.js';
import { attempt, jobFor, post, toast } from '../api.js';
import { addCuts, kept } from '../edits.js';
import { clamp, length } from '../format.js';
import { regions } from '../framing.js';
import { onFrames, panLayout, zoomLayout } from '../preview.js';
import { app } from '../state.js';
import { Button, Choice, Colour, Slider, Switch } from '../ui.js';

const percent = (v) => `%${Math.round(v * 100)}`;
const times = (v) => `${v.toLocaleString('tr', { maximumFractionDigits: 2 })}×`;

const MODES = [
  ['fill', 'Doldur', html`<rect x="6" y="3" width="24" height="42" rx="3" /><circle cx="18" cy="19" r="5" class="cut" /><path class="cut" d="M8 43c1-9 5-13 10-13s9 4 10 13z" />`],
  ['track', 'Yüzü takip et', html`<rect x="6" y="3" width="24" height="42" rx="3" /><circle cx="18" cy="22" r="6" class="cut" /><path class="line" d="M10 16v-4h4M26 16v-4h-4M10 28v4h4M26 28v4h-4" />`],
  ['split', 'Kamera ve oyun', html`<rect x="6" y="3" width="24" height="42" rx="3" /><path class="gap" d="M6 18h24" /><circle cx="18" cy="9.500" r="3" class="cut" /><path class="cut" d="M12 17c.5-3 3-4 6-4s5.500 1 6 4z" /><path class="cut" d="M12 26h12v11H12z" />`],
  ['fit', 'Sığdır', html`<rect x="6" y="3" width="24" height="42" rx="3" /><path class="cut" d="M6 16h24v15H6z" />`],
];

export function Framing({ editor, player }) {
  const { layout } = editor.edit.value, { mode } = layout, clip = editor.clip.value;
  const set = (path, value) => editor.put(['layout', ...path], value);
  const done = editor.seal;
  return html`<fieldset class="modes"><legend>Kadraj</legend>${MODES.map(([key, text, art]) => html`<label key=${key}>
      <input type="radio" name="mode" checked=${mode === key} onChange=${() => editor.put(['layout', 'mode'], key, null)} />
      <svg viewBox="0 0 36 48" aria-hidden="true">${art}</svg><span>${text}</span></label>`)}</fieldset>
    ${mode === 'track' && html`<p class="note">${clip.faces.length ? 'Yüz yer değiştirdikçe kadraj onunla kayar.' : jobFor('faces', editor.project.id, clip.id) ? 'Yüzler aranıyor.' : 'Bu kesitte yüz bulunamadı, kadraj ortada kalır.'}</p>`}
    <${SourceView} editor=${editor} player=${player} />
    ${mode === 'fill' || mode === 'track' ? html`<${Slider} label="Yakınlaştır" min=${1} max=${4} step=${0.01} value=${layout.fill.zoom} show=${times} reset=${1} onInput=${(v) => set(['fill', 'zoom'], v)} onDone=${done} />` : null}
    ${mode === 'fit' && html`<${Slider} label="Yakınlaştır" min=${1} max=${3.2} step=${0.01} value=${layout.fit.zoom} show=${times} reset=${1} onInput=${(v) => set(['fit', 'zoom'], v)} onDone=${done} />
      <${Choice} label="Boşluklar" options=${[['blur', 'Bulanık video'], ['black', 'Siyah']]} value=${layout.fit.bg} onChange=${(v) => set(['fit', 'bg'], v)} />`}
    ${mode === 'split' && html`<${Slider} label="Kamera alanı" min=${0.2} max=${0.7} step=${0.01} value=${layout.split.ratio} show=${percent} reset=${0.36} onInput=${(v) => set(['split', 'ratio'], v)} onDone=${done} />
      <${Slider} label="Kamerayı yakınlaştır" min=${0} max=${0.95} step=${0.005} value=${1 - layout.split.cam.w} show=${(v) => times(1 / (1 - v))} onInput=${(v) => set(['split', 'cam', 'w'], clamp(1 - v, 0.05, 1))} onDone=${done} />
      <${Slider} label="Oyunu yakınlaştır" min=${1} max=${4} step=${0.01} value=${layout.split.game.zoom} show=${times} reset=${1} onInput=${(v) => set(['split', 'game', 'zoom'], v)} onDone=${done} />
      <${Choice} label="Kamera nerede" options=${[[true, 'Üstte'], [false, 'Altta']]} value=${layout.split.cam_first} onChange=${(v) => set(['split', 'cam_first'], v)} />
      ${clip.cam && html`<${Button} onClick=${() => editor.put(['layout', 'split', 'cam'], clip.cam, null)}>Kamerayı kendisi bulsun<//>`}`}`;
}

/** The whole source frame with the parts in use. Boxes can be dragged and resized. */
function SourceView({ editor, player }) {
  const canvas = useRef(), { width, height } = editor.media;
  useEffect(() => {
    if (!player) return;
    const el = canvas.current, ctx = el.getContext('2d'), { video } = player, stop = new AbortController();
    let time = video.currentTime, drag = null;
    const current = () => regions(editor.edit.value.layout, editor.clip.value.faces, width, height, time);
    const paint = () => {
      const ratio = Math.min(devicePixelRatio || 1, 2), box = el.getBoundingClientRect();
      if (!box.width) return;
      if (el.width !== Math.round(box.width * ratio)) { el.width = Math.round(box.width * ratio); el.height = Math.round(box.height * ratio); }
      const k = el.width / width, list = current();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      if (video.videoWidth) ctx.drawImage(video, 0, 0, el.width, el.height); else { ctx.fillStyle = '#000'; ctx.fillRect(0, 0, el.width, el.height); }
      // Everything that will not be in the video fades back.
      ctx.fillStyle = 'rgba(0,0,0,.62)';
      ctx.beginPath(); ctx.rect(0, 0, el.width, el.height);
      for (const { src } of list) { ctx.moveTo(src.x * k, src.y * k); ctx.lineTo(src.x * k, (src.y + src.h) * k); ctx.lineTo((src.x + src.w) * k, (src.y + src.h) * k); ctx.lineTo((src.x + src.w) * k, src.y * k); ctx.closePath(); }
      ctx.fill(list.length > 1 ? 'nonzero' : 'evenodd');
      for (const { id, src } of list) {
        const x = src.x * k, y = src.y * k, w = src.w * k, h = src.h * k, line = 2 * ratio;
        if (list.length > 1) { ctx.save(); ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip(); ctx.drawImage(video, 0, 0, el.width, el.height); ctx.restore(); }
        ctx.fillStyle = '#ffd21f';
        const bar = 5 * ratio;
        ctx.fillRect(Math.max(0, x - bar), y, bar, h); ctx.fillRect(Math.min(el.width - bar, x + w), y, bar, h);
        ctx.strokeStyle = '#000'; ctx.lineWidth = line / 2;
        if (id === 'cam') {
          ctx.strokeStyle = '#ffd21f'; ctx.lineWidth = line; ctx.strokeRect(x, y, w, h);
          const s = 9 * ratio; ctx.fillRect(x + w - s, y + h - s, s * 1.4, s * 1.4);
        }
      }
    };
    const place = (e) => { const r = el.getBoundingClientRect(); return { x: ((e.clientX - r.left) / r.width) * width, y: ((e.clientY - r.top) / r.height) * height, slack: ((e.pointerType === 'touch' ? 26 : 12) / r.width) * width }; };
    const inside = (p, { src: r }) => p.x >= r.x && p.x <= r.x + r.w && p.y >= r.y && p.y <= r.y + r.h;
    const corner = (p, r) => r.id === 'cam' && Math.abs(p.x - r.src.x - r.src.w) < p.slack && Math.abs(p.y - r.src.y - r.src.h) < p.slack;
    const find = (p) => { const list = current(), cam = list.find((r) => r.id === 'cam'); return cam && corner(p, cam) ? { region: cam, resize: true } : { region: cam && inside(p, cam) ? cam : list.find((r) => inside(p, r)) || list[0] }; };
    const on = (kind, fn, more) => el.addEventListener(kind, fn, { signal: stop.signal, ...more });
    on('pointerdown', (e) => { el.setPointerCapture(e.pointerId); const p = place(e); drag = { ...find(p), last: p }; });
    on('pointermove', (e) => {
      const p = place(e);
      if (!drag) { el.style.cursor = find(p).resize ? 'nwse-resize' : 'grab'; return; }
      const { layout } = editor.edit.value, region = current().find((r) => r.id === drag.region.id);
      if (!region) return;
      if (drag.resize) editor.put(['layout', 'split', 'cam', 'w'], clamp((p.x - region.src.x) / width, 0.05, 1), 'cam-size');
      else {
        // Here the box moves, not the picture, so the direction is reversed and measured in source pixels.
        const k = region.dst.w / region.src.w;
        editor.put(['layout'], panLayout(layout, region, -(p.x - drag.last.x) * k, -(p.y - drag.last.y) * k, width, height), 'pan');
      }
      drag.last = p;
    });
    const end = () => { drag = null; editor.seal(); };
    on('pointerup', end); on('pointercancel', end);
    on('wheel', (e) => { e.preventDefault(); editor.put(['layout'], zoomLayout(editor.edit.value.layout, find(place(e)).region.id, Math.exp(-e.deltaY * 0.0015)), 'zoom'); }, { passive: false });
    const frames = onFrames(video, (t) => { time = t; paint(); }), edits = effect(() => { editor.edit.value; editor.clip.value.faces; paint(); });
    const size = new ResizeObserver(paint);
    size.observe(el);
    return () => { stop.abort(); frames(); edits(); size.disconnect(); };
  }, [player]);
  return html`<div class="source"><canvas ref=${canvas} style=${`aspect-ratio:${width}/${height}`} aria-label="Kaynak görüntü ve seçili kadraj"></canvas>
    <p class="note">Sarı çerçeveyi sürükle, tekerlekle yakınlaştır.</p></div>`;
}

function Sample({ style }) {
  const plate = style.plate || style.active, box = style.mode === 'box', words = style.mode === 'word' ? ['Böyle'] : ['Böyle', 'görünür'];
  const text = (w) => (style.upper ? w.toLocaleUpperCase('tr') : w);
  const stroke = style.outline_w ? `-webkit-text-stroke:${style.outline_w / 15}px ${style.outline}` : '';
  return html`<span class="sample" style=${`font-family:"${style.font}";font-size:${style.upper ? 15 : 17}px;color:${style.color};${stroke};${style.mode === 'line' && style.plate ? `background:${style.plate}b8;border-radius:4px;padding:3px 7px` : ''}`}>
    ${words.map((w, i) => html`${i ? ' ' : ''}<i style=${i === words.length - 1 && style.mode !== 'line' ? `color:${style.active};${box ? `background:${plate};border-radius:4px;padding:0 5px;-webkit-text-stroke:0` : ''}` : ''}>${text(w)}</i>`)}</span>`;
}

export function CaptionStyle({ editor }) {
  const { presets, fonts } = app.value, style = editor.edit.value.captions;
  const set = (key, value) => editor.put(['captions', key], value);
  const choose = (key) => { const { label, ...look } = presets[key]; editor.change({ edit: { ...editor.edit.value, captions: { ...style, ...look, preset: key, on: true } } }); };
  return html`<${Switch} label="Altyazıyı göster" checked=${style.on} onChange=${(v) => set('on', v)} />
    <fieldset class="presets" disabled=${!style.on}><legend>Stil</legend>${Object.entries(presets).map(([key, look]) => html`<label key=${key}>
      <input type="radio" name="preset" checked=${style.preset === key} onChange=${() => choose(key)} onClick=${() => style.preset === key && choose(key)} />
      <span class="tile"><${Sample} style=${look} /></span><span>${look.label}</span></label>`)}</fieldset>
    <${Slider} label="Yazı boyutu" min=${36} max=${180} value=${style.size} onInput=${(v) => set('size', v)} onDone=${editor.seal} />
    <${Slider} label="Yükseklik" min=${0.06} max=${0.94} step=${0.005} value=${1 - style.y} show=${percent} reset=${0.32} onInput=${(v) => set('y', Math.round((1 - v) * 1000) / 1000)} onDone=${editor.seal} />
    <${Slider} label="Aynı anda kelime" min=${1} max=${10} value=${style.max_words} onInput=${(v) => set('max_words', v)} onDone=${editor.seal} />
    <div class="colours">
      <${Colour} label="Yazı" value=${style.color} onInput=${(v) => set('color', v)} onDone=${editor.seal} />
      ${style.mode !== 'line' && style.mode !== 'word' && html`<${Colour} label="Söylenen kelime" value=${style.active} onInput=${(v) => set('active', v)} onDone=${editor.seal} />`}
      ${(style.mode === 'box' || style.mode === 'line') && html`<${Colour} label="Zemin" value=${style.plate} fallback="#000000" optional=${style.mode === 'line'} onInput=${(v) => set('plate', v)} onDone=${editor.seal} />`}
      <${Colour} label="Kenar" value=${style.outline} onInput=${(v) => set('outline', v)} onDone=${editor.seal} />
    </div>
    <details class="more"><summary>İnce ayar</summary>
      <label class="field">Yazı tipi<select value=${style.font} onChange=${(e) => set('font', e.target.value)}>${Object.keys(fonts).map((f) => html`<option key=${f} selected=${f === style.font}>${f}</option>`)}</select></label>
      <label class="field">Canlandırma<select value=${style.mode} onChange=${(e) => set('mode', e.target.value)}>
        ${[['highlight', 'Söylenen kelime renklenir'], ['box', 'Söylenen kelime kutuya girer'], ['word', 'Kelimeler tek tek çıkar'], ['reveal', 'Kelimeler söylendikçe belirir'], ['line', 'Satır sabit durur']].map(([v, t]) => html`<option key=${v} value=${v} selected=${v === style.mode}>${t}</option>`)}</select></label>
      <${Slider} label="Kenar kalınlığı" min=${0} max=${20} step=${0.5} value=${style.outline_w} onInput=${(v) => set('outline_w', v)} onDone=${editor.seal} />
      <${Slider} label="Gölge" min=${0} max=${14} step=${0.5} value=${style.shadow} onInput=${(v) => set('shadow', v)} onDone=${editor.seal} />
      <${Slider} label="En fazla satır" min=${1} max=${3} value=${style.max_lines} onInput=${(v) => set('max_lines', v)} onDone=${editor.seal} />
      <${Switch} label="Büyük harf" checked=${style.upper} onChange=${(v) => set('upper', v)} />
      <${Switch} label="Kelime büyüyerek çıksın" checked=${style.pop} onChange=${(v) => set('pop', v)} />
    </details>`;
}

export function Texts({ editor }) {
  const { title, handle } = editor.edit.value, area = useRef();
  const set = (part, key, value) => editor.put([part, key], value);
  return html`<section class="group-box">
      <${Switch} label="Başlık" hint="İlk saniyede durduran cümle" checked=${title.on} onChange=${(v) => { set('title', 'on', v); if (v) setTimeout(() => area.current?.focus(), 50); }} />
      ${title.on && html`<textarea ref=${area} rows="3" maxlength="300" placeholder="Örneğin: Bu taktiği kimse denemedi" aria-label="Başlık metni" value=${title.text} onInput=${(e) => set('title', 'text', e.target.value)} onBlur=${editor.seal}></textarea>
        <${Slider} label="Yazı boyutu" min=${30} max=${120} value=${title.size} onInput=${(v) => set('title', 'size', v)} onDone=${editor.seal} />
        <${Choice} label="Ne kadar dursun" options=${[[0, 'Hep'], [3, '3 sn'], [5, '5 sn'], [10, '10 sn']]} value=${title.seconds} onChange=${(v) => set('title', 'seconds', v)} />
        <div class="colours"><${Colour} label="Yazı" value=${title.color} onInput=${(v) => set('title', 'color', v)} onDone=${editor.seal} />
          <${Colour} label="Zemin" value=${title.plate} optional fallback="#FFFFFF" onInput=${(v) => set('title', 'plate', v)} onDone=${editor.seal} /></div>`}
    </section>
    <section class="group-box">
      <${Switch} label="Kullanıcı adı" hint="Videonun altında küçük yazı" checked=${handle.on} onChange=${(v) => set('handle', 'on', v)} />
      ${handle.on && html`<input type="text" maxlength="60" placeholder="@kullaniciadi" aria-label="Kullanıcı adı" value=${handle.text} onInput=${(e) => set('handle', 'text', e.target.value)} onBlur=${editor.seal} />`}
    </section>
    <p class="note">Yazıları önizlemenin üzerinde yukarı aşağı sürükleyebilirsin.</p>`;
}

export function Sound({ editor }) {
  const edit = editor.edit.value, { audio, speed } = edit, [busy, setBusy] = useState(false);
  const set = (key, value) => editor.put(['audio', key], value);
  const quiet = async () => {
    setBusy(true);
    await editor.save();
    const found = await attempt(() => post(`${editor.base}/silence`));
    setBusy(false);
    if (!found) return;
    const now = editor.edit.value, cuts = addCuts(now.cuts, found.cuts), saved = kept(now) - kept({ ...now, cuts });
    if (saved < 0.1) { toast('Kesilecek sessizlik yok.'); return; }
    editor.change({ edit: { ...now, cuts } });
    toast(`${length(saved)} sessizlik kesildi.`, 'info', { label: 'Geri al', run: editor.undo });
  };
  return html`<${Slider} label="Hız" min=${0.5} max=${2} step=${0.05} value=${speed} show=${times} reset=${1} onInput=${(v) => editor.put(['speed'], v)} onDone=${editor.seal} />
    <div class="action-row"><p><b>Sessizlikleri at</b><small>Konuşmalar arasındaki boşlukları keser, video hızlanır.</small></p><${Button} icon="scissors" busy=${busy} onClick=${quiet}>At<//></div>
    <${Choice} label="Küfürler" options=${[['off', 'Kalsın'], ['mute', 'Sustur'], ['bleep', 'Biple']]} value=${audio.censor} onChange=${(v) => set('censor', v)} />
    ${audio.censor !== 'off' && html`<p class="note">${editor.flagged.value.size ? `${editor.flagged.value.size} kelime sansürleniyor. Altyazıda da yıldızlanır.` : 'Bu kesitte sansürlenecek kelime bulunamadı. Metinden kendin seçebilirsin.'}</p>`}
    <${Switch} label="Ses seviyesini TikTok'a göre ayarla" hint="Kısık videolar yükselir, bağıranlar yumuşar" checked=${audio.normalize} onChange=${(v) => set('normalize', v)} />
    ${!audio.normalize && html`<${Slider} label="Ses" min=${-20} max=${12} step=${0.5} value=${audio.gain} show=${(v) => `${v > 0 ? '+' : ''}${v} dB`} reset=${0} onInput=${(v) => set('gain', v)} onDone=${editor.seal} />`}`;
}
