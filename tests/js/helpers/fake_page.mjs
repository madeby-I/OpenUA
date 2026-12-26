// Just enough of a page for the chat's own code to run in Node: an element knows the HTML it was given, finds a
// child when that HTML names it, and keeps the listeners put on it. Layout, focus and events are proven in a browser.
const named = (selector) => selector.replace(/^[.#[]|[\]"]/g, '').split(/[=:[]/)[0];

export class FakeElement {
  constructor(html = '', parent = null) { Object.assign(this, { html, parent, extra: '', value: '', checked: false, disabled: false, hidden: false, open: true, textContent: '', dataset: {}, style: {}, children: new Map(), listeners: {} }); }
  classList = { toggle() {}, add() {}, remove() {}, contains: () => false };
  get innerHTML() { return this.html + this.extra; }
  set innerHTML(html) { this.html = html; this.extra = ''; this.children.clear(); }
  set outerHTML(html) { this.replacedBy = html; }
  get firstElementChild() { return this.querySelector('div'); }
  insertAdjacentHTML(_, html) { this.extra += html; this.parent?.insertAdjacentHTML(_, html); }
  querySelector(selector) {
    if (!this.innerHTML.includes(named(selector))) return null;
    if (!this.children.has(selector)) {
      const child = new FakeElement(this.innerHTML, this);
      if (selector === 'select') child.value = this.innerHTML.match(/<option value="([^"]*)"/)?.[1] || ''; // as a browser does
      this.children.set(selector, child);
    }
    return this.children.get(selector);
  }
  querySelectorAll() { return []; }
  closest() { return new FakeElement(); }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  fire(type, event = {}) { return Promise.all((this.listeners[type] || []).map((f) => f({ preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this, ...event }))); }
  setAttribute() {}
  removeAttribute() {}
  focus() {}
  remove() {}
  contains() { return true; }
}

/** Put a document and a window in place. `emit(type, event)` sends an event to the window. */
export function fakePage() {
  const listeners = {};
  const on = (type, listener) => { (listeners[type] ||= []).push(listener); };
  const fire = (type, event) => (listeners[type] || []).forEach((f) => f(event));
  globalThis.document = { documentElement: { dataset: {} }, addEventListener: on, dispatchEvent: (event) => fire(event.type, event), createElement: () => new FakeElement() };
  globalThis.window = { addEventListener: on, innerHeight: 800 };
  return { emit: fire };
}
