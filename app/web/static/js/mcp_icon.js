/* mcp_icon.js — hydrate a source/catalog-entry icon slot with its real
   vendor mark (static/icons/mcp/<slug>.svg), falling back to a colored
   initials monogram when no mark exists for that slug. Paired CSS:
   css/mcp_icon.css. Shared by the MCP sources list, the catalog grid, the
   connect modal, and the source Detail page — one hydration path so all
   four render the same source identically. */
(function (window) {
  'use strict';

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function initials(name) {
    const words = String(name || '?').trim().split(/\s+/).filter(Boolean);
    if (!words.length) return '?';
    if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
    return (words[0][0] + words[1][0]).toUpperCase();
  }

  // Not every catalog entry has a real vendor mark yet (a brand with no SVG
  // in static/icons/mcp/, or one deliberately left out — see mcp_icon.css).
  // Those fall back to an initials monogram, and a flat gray monogram next
  // to real logos reads as "broken" (UX review). Reusing the existing
  // --ds-kind-* categorical tokens (already dark-mode-safe, no new raw hex)
  // gives each one a stable, distinct tint instead — same idea as a
  // Slack/Google Calendar colored-initial avatar.
  const MONO_HUES = ['data', 'plugin', 'memory', 'library', 'recipe', 'skill', 'agent'];
  function monoHueClass(seed) {
    let h = 0;
    for (const ch of String(seed)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return `mcp-mono--${MONO_HUES[h % MONO_HUES.length]}`;
  }

  function hydrate(root) {
    (root || document).querySelectorAll('.mcp-icon-slot[data-hydrate]').forEach(slot => {
      slot.removeAttribute('data-hydrate');
      const slug = slot.dataset.slug;
      const name = slot.dataset.name || '';
      if (slug) {
        const img = document.createElement('img');
        img.alt = '';
        img.src = `/static/icons/mcp/${encodeURIComponent(slug)}.svg`;
        img.onerror = () => {
          slot.classList.remove('mcp-icon-swatch');
          slot.classList.add('mcp-mono', monoHueClass(slug || name));
          slot.textContent = initials(name);
        };
        slot.classList.add('mcp-icon-swatch');
        slot.appendChild(img);
      } else {
        slot.classList.add('mcp-mono', monoHueClass(name));
        slot.textContent = initials(name);
      }
    });
  }

  function slotHtml(sizeClass, slug, name) {
    return `<span class="mcp-icon-slot ${esc(sizeClass)}" data-hydrate data-slug="${esc(slug || '')}" data-name="${esc(name)}"></span>`;
  }

  window.McpIcon = { hydrate: hydrate, slotHtml: slotHtml, initials: initials };
})(window);
