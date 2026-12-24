// Small set of shared controls.
import { html, useEffect, useRef, useState } from '/vendor/preact.js';

// 20x20 icons. Entries are [stroked path, filled path].
const ICONS = {
  play: ['', 'M6 3.500v13l10.500-6.500z'],
  pause: ['', 'M5.500 4h3v12h-3zM11.500 4h3v12h-3z'],
  scissors: ['M7.400 6.800 17 15M7.400 13.200 17 5M3.200 5.500a2.300 2.300 0 1 0 4.600 0 2.300 2.300 0 1 0-4.600 0M3.200 14.500a2.300 2.300 0 1 0 4.600 0 2.300 2.300 0 1 0-4.600 0'],
  undo: ['M7 4 3 8l4 4M3.500 8H12a4 4 0 0 1 0 8H8'],
  redo: ['m13 4 4 4-4 4M16.500 8H8a4 4 0 0 0 0 8h4'],
  back: ['m12 4-6 6 6 6'],
  close: ['m5 5 10 10M15 5 5 15'],
  search: ['M4 9a5 5 0 1 0 10 0A5 5 0 1 0 4 9M13 13l4 4'],
  phone: ['M6 2.500h8a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1zM9 14.500h2'],
  sliders: ['M3 6h6M13 6h4M3 14h2M9 14h8M9 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M5 14a2 2 0 1 0 4 0 2 2 0 1 0-4 0'],
  download: ['M10 3v9M6 8.500l4 4 4-4M4 16.500h12'],
  folder: ['M2.500 15.500v-11H8L10 7h7.500v8.500z'],
  copy: ['M7.500 7.500h9v9h-9zM12.500 7.500v-4h-9v9h4'],
  check: ['m4 10.500 4 4 8-9'],
  plus: ['M10 4v12M4 10h12'],
  trash: ['M4 6h12M8 6V3.500h4V6M5.500 6l.8 10.500h7.400L14.500 6'],
  volume: ['M13 7.500a3.500 3.500 0 0 1 0 5M15 5a7 7 0 0 1 0 10M3 8v4h3l4 3.500v-11L6 8z'],
  muted: ['m13.500 8 4 4M17.500 8l-4 4M3 8v4h3l4 3.500v-11L6 8z'],
  eye: ['M2 10s3-5 8-5 8 5 8 5-3 5-8 5-8-5-8-5zM7.700 10a2.300 2.300 0 1 0 4.600 0 2.300 2.300 0 1 0-4.600 0'],
  hidden: ['M2 10s3-5 8-5 8 5 8 5-3 5-8 5-8-5-8-5zM4 3l12 14'],
  help: ['M7.800 7.800a2.300 2.300 0 1 1 3.300 2.100c-.8.4-1.100.8-1.100 1.600M10 14v.1M2.500 10a7.500 7.500 0 1 0 15 0 7.500 7.500 0 1 0-15 0'],
  share: ['M10 12V3M6.500 6 10 2.500 13.500 6M6 9H4v8h12V9h-2'],
  refresh: ['M15.500 6A7 7 0 1 0 17 10M16 2.500V6.500h-4'],
  back5: ['m9 5-5 5 5 5M16 5l-5 5 5 5'],
  next5: ['m4 5 5 5-5 5M11 5l5 5-5 5'],
};

export function Icon({ name, size = 20 }) {
  const [line, fill] = ICONS[name];
  return html`<svg class="icon" width=${size} height=${size} viewBox="0 0 20 20" aria-hidden="true">
    ${line && html`<path d=${line} fill="none" stroke="currentColor" stroke-width="1.800" stroke-linecap="round" stroke-linejoin="round" />`}
    ${fill && html`<path d=${fill} fill="currentColor" />`}
  </svg>`;
}

/** kind: primary (yellow, one per view), solid (black), plain (outlined), quiet (no box). */
export function Button({ kind = 'plain', icon, busy = false, disabled = false, label, class: extra = '', children, ...rest }) {
  const only = icon && !children;
  return html`<button type="button" class=${`button ${kind} ${only ? 'square' : ''} ${extra}`} aria-label=${label} title=${label}
      aria-busy=${busy} disabled=${busy || disabled} ...${rest}>
    ${icon && html`<${Icon} name=${icon} />`}${children && html`<span>${children}</span>`}
  </button>`;
}

export function Slider({ label, value, min, max, step = 1, show = (v) => v, reset, onInput, onDone, hint }) {
  const id = useRef(`s${Math.random().toString(36).slice(2, 8)}`).current;
  const fill = ((value - min) / (max - min)) * 100;
  return html`<div class="slider">
    <label for=${id}>${label}</label>
    <output for=${id}>${show(value)}</output>
    <input id=${id} type="range" min=${min} max=${max} step=${step} value=${value} style=${`--fill:${fill}%`}
      aria-valuetext=${String(show(value))} title=${reset === undefined ? hint : 'Sıfırlamak için çift tıkla'}
      onInput=${(e) => onInput(Number(e.target.value))} onChange=${onDone}
      onDblClick=${() => { if (reset !== undefined) { onInput(reset); onDone?.(); } }} />
  </div>`;
}

export function Switch({ label, checked, onChange, hint }) {
  return html`<label class="switch">
    <input type="checkbox" role="switch" checked=${checked} onChange=${(e) => onChange(e.target.checked)} />
    <span class="switch-track" aria-hidden="true"></span>
    <span class="switch-text">${label}${hint && html`<small>${hint}</small>`}</span>
  </label>`;
}

/** options: [value, label] pairs. */
export function Choice({ label, options, value, onChange }) {
  const name = useRef(`c${Math.random().toString(36).slice(2, 8)}`).current;
  return html`<fieldset class="choice">
    <legend>${label}</legend>
    <div>${options.map(([key, text]) => html`<label key=${key}>
      <input type="radio" name=${name} checked=${key === value} onChange=${() => onChange(key)} /><span>${text}</span>
    </label>`)}</div>
  </fieldset>`;
}

export function Colour({ label, value, fallback = '#ffffff', optional = false, onInput, onDone }) {
  return html`<div class="colour">
    <label><input type="color" value=${value || fallback} data-none=${!value} onInput=${(e) => onInput(e.target.value.toUpperCase())} onChange=${onDone} />
      <span>${label}</span></label>
    ${optional && html`<button type="button" class="link" onClick=${() => { onInput(value ? '' : fallback); onDone?.(); }}>${value ? 'Kaldır' : 'Ekle'}</button>`}
  </div>`;
}

export function Progress({ value, label, onCancel }) {
  const known = value > 0.001;
  return html`<div class="progress" role="status">
    <div class="progress-text"><span>${label}</span>${known && html`<b>%${Math.round(value * 100)}</b>`}</div>
    <div class="progress-bar" data-unknown=${!known}><i style=${`width:${known ? value * 100 : 30}%`}></i></div>
    ${onCancel && html`<button type="button" class="link" onClick=${onCancel}>Vazgeç</button>`}
  </div>`;
}

export function Dialog({ title, onClose, wide = false, children }) {
  const ref = useRef();
  useEffect(() => {
    const el = ref.current;
    el.showModal();
    return () => el.close();
  }, []);
  return html`<dialog ref=${ref} class=${wide ? 'dialog wide' : 'dialog'} aria-label=${title}
      onCancel=${(e) => { e.preventDefault(); onClose(); }} onClick=${(e) => e.target === ref.current && onClose()}>
    <div class="dialog-body">
      <header><h2>${title}</h2><${Button} kind="quiet" icon="close" label="Kapat" onClick=${onClose} /></header>
      ${children}
    </div>
  </dialog>`;
}

/** A button that asks once more before doing something that cannot be undone. */
export function ConfirmButton({ ask, onConfirm, ...rest }) {
  const [armed, arm] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = setTimeout(() => arm(false), 4000);
    return () => clearTimeout(timer);
  }, [armed]);
  if (!armed) return html`<${Button} ...${rest} onClick=${(e) => { e.stopPropagation(); arm(true); }} />`;
  return html`<${Button} kind="danger" onClick=${(e) => { e.stopPropagation(); onConfirm(); }}>${ask}<//>`;
}

export function Tabs({ tabs, value, onChange, label }) {
  const move = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.stopPropagation();
    const at = tabs.findIndex(([key]) => key === value);
    onChange(tabs[(at + step + tabs.length) % tabs.length][0]);
    requestAnimationFrame(() => e.target.parentElement.querySelector('[aria-selected=true]')?.focus());
  };
  return html`<div class="tabs" role="tablist" aria-label=${label} onKeyDown=${move}>
    ${tabs.map(([key, text, note]) => html`<button key=${key} type="button" role="tab" aria-selected=${key === value} tabindex=${key === value ? 0 : -1}
      onClick=${() => onChange(key)}>${text}${note ? html` <small>${note}</small>` : ''}</button>`)}
  </div>`;
}

const TYPING = 'input:not([type=range]):not([type=checkbox]):not([type=radio]):not([type=color]), textarea, select, [contenteditable]';

/**
 * Page-wide shortcuts: { ' ': fn, 'shift+ArrowLeft': fn, 'mod+z': fn }. Ignored while typing or when a dialog is open.
 */
export function useShortcuts(map) {
  const latest = useRef(map);
  latest.current = map;
  useEffect(() => {
    const onKey = (e) => {
      if (document.querySelector('dialog[open]') || e.target.matches?.(TYPING)) return;
      const key = e.key.length === 1 ? e.key.toLocaleLowerCase('en') : e.key;
      const name = `${e.ctrlKey || e.metaKey ? 'mod+' : ''}${e.altKey ? 'alt+' : ''}${e.shiftKey ? 'shift+' : ''}${key}`;
      const run = latest.current[name];
      if (!run) return;
      // Keep native behaviour for people who navigate with the keyboard.
      const focused = e.target.matches?.('button, a, input, [role=tab]') && e.target.matches(':focus-visible');
      if (focused && (key === ' ' || key === 'Enter' || key.startsWith('Arrow'))) return;
      e.preventDefault();
      run(e);
    };
    addEventListener('keydown', onKey);
    return () => removeEventListener('keydown', onKey);
  }, []);
}
