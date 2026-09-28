// Execute the shipped page script against its rendered DOM, with controlled
// network completion. Layout and native radio keys are checked in a browser.
const fs = require('fs');
const vm = require('vm');
const { El, doc, win } = require('./dom_shim.js');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
function build(node) {
    if (typeof node === 'string') return doc.createTextNode(node);
    const el = new El(node.tag);
    for (const [k, v] of Object.entries(node.attrs)) el.setAttribute(k, v);
    el.hidden = el.hasAttribute('hidden');
    node.children.forEach(child => el.appendChild(build(child)));
    return el;
}
input.tree.forEach(node => doc.appendChild(build(node)));
doc.getElementById = id => doc.querySelector('#' + id);
doc.createElementNS = (_ns, tag) => doc.createElement(tag);
Object.defineProperty(El.prototype, 'firstElementChild', { get() { return this.children[0]; } });
const originalHTML = Object.getOwnPropertyDescriptor(El.prototype, 'innerHTML');
Object.defineProperty(El.prototype, 'innerHTML', {
    get() { return this.markup ?? this.textContent.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); },
    set(v) { this.markup = v; originalHTML.set.call(this, v); },
});
win.location = new URL(input.url);
let reloads = 0;
win.location.reload = () => { reloads++; };
win.scrollTo = () => {};
let history = [win.location.href], position = 0;
const browserHistory = { pushState(_state, _title, url) {
    win.location = new URL(url); history = history.slice(0, ++position); history.push(win.location.href);
} };
const requests = [];
let finish;
const tokenRead = new Promise(resolve => { finish = resolve; });
const fetch = async url => {
    requests.push(url);
    if (url.includes('/tokens?')) return tokenRead;
    return { ok: true, json: async () => ({ rows: [], total: 0, summary: {}, has_more: false }) };
};
const context = { window: win, document: doc, history: browserHistory, URL, URLSearchParams, fetch,
    sessionStorage: win.localStorage, console };
vm.runInNewContext(input.script, context);
const q = sel => doc.querySelector(sel);
function event(el, type, extra = {}) {
    for (const fn of el.listeners[type] || []) fn({ target: el, button: 0, preventDefault() {}, ...extra });
}
function state() {
    return {
        reloads,
        metric: doc.querySelectorAll('[name="activity-rhythm"]').find(el => el.checked).value,
        visible: ['sessions', 'tokens', 'prompts'].filter(m => !q('#act-rhythm-' + m).hidden),
        view: q('.act-views .is-active').dataset.view,
        kpi: q('[data-token-value]').textContent, note: q('[data-token-note]').textContent,
        total: q('[data-tok-sum="total"]').textContent,
        ready: !q('#act-rhythm-tokens [data-state="ready"]').hidden,
        loading: q('#act-rhythm-tokens [data-state="loading"]').textContent,
        url: win.location.href,
        links: doc.querySelectorAll('.act-period a').map(a => a.getAttribute('href')),
        legend: q('#act-rhythm-legend').textContent,
        description: q('#act-rhythm-description').textContent,
        charts: Object.fromEntries(['sessions', 'tokens', 'prompts'].map(m => {
            const p = q('#act-rhythm-' + m);
            if (!p.querySelector('.act-chart')) return [m, null];
            return [m, {
                values: p.querySelectorAll('.act-chart__track').map(t => Number(t.dataset.value)),
                heights: p.querySelectorAll('.act-chart__bar').map(b => b.style.height),
                rows: p.querySelectorAll('tbody tr').map(r => r.children.map(c => c.textContent)),
                ticks: p.querySelectorAll('.act-chart__y span').map(t => t.textContent),
                caption: p.querySelector('caption').textContent,
                aria: p.querySelector('.act-chart__bars').getAttribute('aria-label'),
                tooltip: p.querySelector('.act-tip').innerHTML,
            }];
        })), requests: [...requests],
    };
}
(async () => {
    const out = [state()];
    for (const [action, value, responseDate] of input.steps) {
        if (action === 'metric') {
            const el = q('[name="activity-rhythm"][value="' + value + '"]');
            doc.querySelectorAll('[name="activity-rhythm"]').forEach(radio => radio.checked = radio === el);
            event(el, 'change');
        } else if (action === 'view') event(q('.act-views [data-view="' + value + '"]'), 'click');
        else if (action === 'back' || action === 'forward') {
            position += action === 'back' ? -1 : 1;
            win.location = new URL(history[position]);
            event(win, 'popstate');
        } else if (action === 'url') {
            win.location = new URL(value, win.location); event(win, 'popstate');
        } else if (action === 'resolve') {
            finish({ ok: true, headers: { get: () => responseDate || null }, json: async () => value });
        } else if (action === 'reject') finish({ ok: false, status: 503 });
        else if (action === 'hover') {
            const panel = q('#act-rhythm-' + value);
            const chart = panel.querySelector('.act-chart');
            const tracks = chart.querySelectorAll('.act-chart__track');
            event(chart, 'pointermove', { target: tracks[tracks.length - 1] });
        } else throw Error('Unknown action ' + action);
        await new Promise(resolve => setImmediate(resolve));
        out.push(state());
    }
    process.stdout.write(JSON.stringify(out));
})().catch(err => { console.error(err); process.exit(1); });
