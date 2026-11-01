(function () {
  'use strict';
  var script = document.querySelector('script[data-collection-map-url],script[data-collection-map]');
  if (!script || document.querySelector('[data-agnes-collection-map-host]')) return;
  var data;
  var mapUrl = script.getAttribute('data-collection-map-url');
  try { data = mapUrl ? { url: mapUrl } : JSON.parse(script.getAttribute('data-collection-map')); } catch (_) { return; }
  var host = document.createElement('div');
  host.setAttribute('data-agnes-collection-map-host', '');
  host.setAttribute('data-agnes-chrome', '');
  var shadow = host.attachShadow({ mode: 'open' });
  var style = document.createElement('style');
  style.textContent = ':host{position:fixed;inset:0;z-index:2147483000;pointer-events:none;font:14px/1.5 system-ui,sans-serif;color:var(--ds-text-primary,CanvasText)}*{box-sizing:border-box}button,a,summary{pointer-events:auto}button{font:inherit;cursor:pointer;border:1px solid var(--ds-border,ButtonBorder);border-radius:6px;background:var(--ds-surface,Canvas);color:inherit;padding:8px 12px}button:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid Highlight;outline-offset:3px}a{color:var(--ds-text-primary,LinkText);overflow-wrap:anywhere}#toggle{position:absolute;left:12px;bottom:12px;box-shadow:var(--ds-shadow-sm,0 2px 6px GrayText)}#panel{position:absolute;left:12px;top:60px;bottom:12px;width:min(420px,calc(100vw - 24px));display:flex;flex-direction:column;overflow:hidden;pointer-events:auto;background:var(--ds-surface,Canvas);border:1px solid var(--ds-border,ButtonBorder);border-radius:8px;box-shadow:var(--ds-shadow-lg,0 4px 18px GrayText);padding:16px}#panel[hidden],#backdrop[hidden]{display:none}#backdrop{position:absolute;inset:0;border:0;border-radius:0;background:color-mix(in srgb,CanvasText 30%,transparent)}nav{overflow:auto;min-height:0;flex:1}header{flex:none;display:flex;justify-content:space-between;align-items:center;gap:12px}h2{font-size:18px;margin:0}ul{list-style:none;margin:8px 0;padding-left:16px}nav>ul{padding-left:0}li{margin:8px 0}summary{cursor:pointer}small{display:block;color:var(--ds-text-muted,GrayText)}[aria-current=page]{font-weight:700;background:var(--ds-state-selected-bg,Highlight);color:var(--ds-text-primary,HighlightText);border-radius:3px;padding:2px 4px}.actions{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0}.locked{display:block}p{margin:12px 0}@media(max-width:600px){#panel{top:0;left:0;bottom:0;width:min(420px,100vw);border-radius:0}#toggle{top:auto;bottom:12px}}';
  shadow.appendChild(style);
  function element(tag, text, attrs) {
    var el = document.createElement(tag);
    if (text) el.textContent = text;
    Object.keys(attrs || {}).forEach(function (key) { el.setAttribute(key, attrs[key]); });
    return el;
  }
  function safeHref(value) {
    if (typeof value !== 'string') return null;
    try {
      var url = new URL(value, location.href);
      return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null;
    } catch (_) { return null; }
  }
  function link(text, url, attrs) {
    var href = safeHref(url);
    return href ? element('a', text, Object.assign({ href: href }, attrs || {})) : element('span', text);
  }
  if (mapUrl) {
    var target = safeHref(mapUrl);
    if (!target || new URL(target).origin !== location.origin) return;
    var control = link('Collection map', target, { id: 'toggle', 'aria-label': 'Open collection map' });
    control.style.cssText = 'pointer-events:auto;border:1px solid var(--ds-border,ButtonBorder);border-radius:6px;background:var(--ds-surface,Canvas);color:var(--ds-text-link,LinkText);padding:8px 12px;text-decoration:none';
    shadow.appendChild(control);
    document.body.appendChild(host);
    return;
  }
  var toggle = element('button', 'Collection map', { id: 'toggle', type: 'button', 'aria-expanded': 'false', 'aria-controls': 'panel' });
  var panel = element('section', '', { id: 'panel', 'aria-label': 'Collection map', hidden: '' });
  var backdrop = element('button', '', { id: 'backdrop', type: 'button', 'aria-label': 'Close collection map', tabindex: '-1', hidden: '' });
  var heading = element('header');
  heading.appendChild(element('h2', 'Collection map'));
  var close = element('button', 'Close', { type: 'button', 'aria-label': 'Close collection map' });
  heading.appendChild(close);
  panel.appendChild(heading);
  var nav = element('nav', '', { 'aria-label': 'Collection structure' });
  panel.appendChild(nav);
  var open = false;
  var wasMobile = false;
  function setOpen(value, focus) {
    var enteringModal = value && matchMedia('(max-width:600px)').matches && (!open || !wasMobile);
    open = value;
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    backdrop.hidden = !open || !matchMedia('(max-width:600px)').matches;
    if (matchMedia('(max-width:600px)').matches) {
      panel.setAttribute('role', 'dialog');
      panel.setAttribute('aria-modal', 'true');
    } else {
      panel.removeAttribute('role');
      panel.removeAttribute('aria-modal');
    }
    if (focus || enteringModal) (open ? close : toggle).focus();
    wasMobile = matchMedia('(max-width:600px)').matches;
  }
  toggle.addEventListener('click', function () { setOpen(!open, true); });
  close.addEventListener('click', function () { setOpen(false, true); });
  backdrop.addEventListener('click', function () { setOpen(false, true); });
  window.addEventListener('resize', function () { setOpen(open, false); });
  shadow.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && open) { setOpen(false, true); event.stopPropagation(); }
    if (event.key !== 'Tab' || !open || !matchMedia('(max-width:600px)').matches) return;
    var focusable = Array.from(panel.querySelectorAll('button,a,summary')).filter(function (item) { return item.getClientRects().length; });
    var first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && shadow.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && shadow.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  if (data.choices) {
    nav.appendChild(element('p', 'This artifact belongs to collections. Choose where to explore it.'));
    var choices = element('ul');
    data.choices.forEach(function (choice) {
      var item = element('li'); item.appendChild(link(choice.title, choice.url)); choices.appendChild(item);
    });
    nav.appendChild(choices);
    if (data.choices_next_url) nav.appendChild(link('More collections', data.choices_next_url));
  } else {
    if (data.root_rebased) nav.appendChild(element('p', 'This map starts at the nearest collection because the full incoming path exceeds the navigation depth.'));
    var children = new Map();
    (data.nodes || []).forEach(function (node) {
      var key = node.parent_id || '';
      if (!children.has(key)) children.set(key, []);
      children.get(key).push(node);
    });
    function branch(parent, seen) {
      var list = element('ul');
      (children.get(parent) || []).forEach(function (node) {
        if (seen.has(node.id)) return;
        var item = element('li');
        var row = element('div');
        if (node.locked) {
          row.appendChild(element('span', '🔒 ' + node.title, { class: 'locked' }));
          if (node.access_url && node.action_label) row.appendChild(link(node.action_label, node.access_url));
          else row.appendChild(element('small', 'Access required'));
        } else {
          row.appendChild(link(node.title, node.url, node.current ? { 'aria-current': 'page' } : {}));
          row.appendChild(element('small', (node.kind === 'page' ? 'Page' : node.kind === 'collection' ? 'Collection' : 'Artifact') + (node.role ? ' · ' + node.role : '') + (node.current ? ' · You are here' : '') + (node.cycle ? ' · Already on this path' : '')));
        }
        var descendants = children.get(node.id);
        if (!node.locked && descendants && descendants.length) {
          var details = element('details');
          details.open = !!(node.ancestor || node.current || !node.parent_id);
          var summary = element('summary'); summary.appendChild(row); details.appendChild(summary);
          var next = new Set(seen); next.add(node.id); details.appendChild(branch(node.id, next));
          if (node.explore_url) details.appendChild(link(node.path.length >= 8 && node.kind === 'collection' ? 'Open as a new map root' : 'Explore this branch in full map', node.explore_url));
          item.appendChild(details);
        } else {
          item.appendChild(row);
          if (!node.locked && node.explore_url) item.appendChild(link(node.path.length >= 8 && node.kind === 'collection' ? 'Open as a new map root' : node.has_more ? 'Explore more' : 'Explore this branch', node.explore_url));
        }
        list.appendChild(item);
      });
      return list;
    }
    nav.appendChild(branch('', new Set()));
    var actions = element('div', '', { class: 'actions' });
    actions.appendChild(link('Open full map', data.map_url));
    if (data.root && data.root.settings_url) actions.appendChild(link('You own this collection · Edit settings', data.root.settings_url));
    panel.appendChild(actions);
    if (data.partial || data.has_more) panel.appendChild(element('p', 'This is a preview. Open the full map to explore more.'));
  }
  shadow.appendChild(toggle); shadow.appendChild(backdrop); shadow.appendChild(panel); document.body.appendChild(host);
  setOpen(!!data.initially_open, false);
  document.addEventListener('click', function (event) {
    var path = event.composedPath ? event.composedPath() : [event.target];
    var anchor = path.find(function (item) { return item && item.tagName === 'A'; });
    if (!anchor) return;
    try {
      var url = new URL(anchor.href, location.href);
      if (url.origin !== location.origin || !/^\/p\/[A-Za-z0-9_-]+(?:\/pages\/[A-Za-z0-9_-]+)?(?:\/v\/[0-9]+)?$/.test(url.pathname)) return;
      url.searchParams.set('collection_map', open ? 'open' : 'closed');
      anchor.href = url.href;
    } catch (_) {}
  }, true);
})();
