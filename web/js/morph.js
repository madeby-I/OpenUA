// Patch a rendered page in place with a freshly rendered copy: only text and attributes that differ
// change, so scroll, focus, typed text, the entrance animation and opened lists all stay as they are.

// State the reader set by hand, which a fresh render does not know about.
const KEPT_CLASSES = ['is-expanded', 'is-open'];
const KEPT_ATTRIBUTES = { DETAILS: ['open'] };

function keepsAttribute(el, name) {
  return (KEPT_ATTRIBUTES[el.nodeName] || []).includes(name) || name === 'data-label';
}

function syncClass(from, to) {
  const next = new Set(to.classList);
  for (const kept of KEPT_CLASSES) if (from.classList.contains(kept)) next.add(kept);
  const value = [...next].join(' ');
  if ((from.getAttribute('class') || '') !== value) from.setAttribute('class', value);
}

function syncAttributes(from, to) {
  for (const { name } of [...from.attributes]) {
    if (name !== 'class' && !to.hasAttribute(name) && !keepsAttribute(from, name)) from.removeAttribute(name);
  }
  for (const { name, value } of [...to.attributes]) {
    if (name === 'class') continue;
    if (from.getAttribute(name) !== value) from.setAttribute(name, value);
  }
  if (from.hasAttribute('class') || to.hasAttribute('class')) syncClass(from, to);
}

/** Make `from` (in the page) look like `to` (detached), reusing every node that still fits. */
export function morph(from, to) {
  if (from.nodeType !== to.nodeType || from.nodeName !== to.nodeName) {
    from.replaceWith(to);
    return;
  }
  if (from.nodeType !== Node.ELEMENT_NODE) {
    if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
    return;
  }
  syncAttributes(from, to);
  const old = [...from.childNodes];
  const next = [...to.childNodes];
  next.forEach((child, i) => (i < old.length ? morph(old[i], child) : from.appendChild(child)));
  old.slice(next.length).forEach((child) => child.remove());
}
