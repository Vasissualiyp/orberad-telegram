// DOM helpers of the page. Text becomes text nodes; there is no way to pass markup through here.

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (name === 'class') el.className = value;
    else if (name === 'text') el.textContent = String(value);
    else if (name.startsWith('on')) el.addEventListener(name.slice(2), value);
    else el.setAttribute(name, value === true ? '' : String(value));
  }
  add(el, kids);
  return el;
}

function add(el, kids) {
  for (const kid of kids.flat(Infinity))
    if (kid != null && kid !== false && kid !== '')
      el.append(typeof kid === 'object' ? kid : String(kid));
}

export function clear(el, ...kids) {
  el.replaceChildren();
  add(el, kids);
  return el;
}

/** Runs `draw`, which replaces what is in `root`; the control that had the focus gets it back. */
export function keepingFocus(root, draw) {
  const name = (el) => el.labels?.[0]?.textContent || el.textContent;
  const same = (wanted) =>
    [...root.querySelectorAll('button, input, select')].filter((el) => name(el) === wanted);
  const at = root.getRootNode().activeElement;
  const wanted = root.contains(at) ? name(at) : '';
  const place = wanted ? same(wanted).indexOf(at) : -1;
  draw();
  if (place >= 0 && !at.isConnected) same(wanted)[place]?.focus();
}

export function button(label, run, kind = '') {
  return h('button', { type: 'button', class: `btn ${kind}`.trim(), onclick: run, text: label });
}
