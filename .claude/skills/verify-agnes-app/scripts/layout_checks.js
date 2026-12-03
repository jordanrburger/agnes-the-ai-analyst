() => {
  const EDGE = 4
  const SANDBOX_CHROME = '.devsw, [data-agnes-sandbox-badge]'
  const MIN_TARGET = 24
  const MAX_SMALL_TARGET = 44
  const SMALL_OVERFLOW = 400
  const vw = window.innerWidth
  const vh = window.innerHeight
  const root = document.documentElement
  const findings = []
  const seen = new Set()

  const describe = (el) => {
    if (!el || el === document.body || el === root) return 'the page'
    const tag = el.tagName.toLowerCase()
    const id = el.id && !/^(_r_|radix-|:r)/.test(el.id) ? `#${el.id}` : ''
    const cls = typeof el.className === 'string' && el.className.trim() ? `.${el.className.trim().split(/\s+/).slice(0, 2).join('.')}` : ''
    const name = (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 40)
    return `${tag}${id}${cls}${name ? ` "${name}"` : ''}`
  }
  const box = (r) => ({ x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) })
  const add = (kind, el, detail, r) => {
    const key = `${kind}|${describe(el)}|${detail}`
    if (seen.has(key)) return
    seen.add(key)
    findings.push({ kind, element: describe(el), detail, box: r ? box(r) : null })
  }
  const styleOf = (el) => getComputedStyle(el)
  const visible = (el) => {
    const r = el.getBoundingClientRect()
    if (r.width < 1 || r.height < 1) return false
    if (typeof el.checkVisibility === 'function') return el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
    const s = styleOf(el)
    return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0.05
  }
  const hiddenForSight = (el) => {
    const r = el.getBoundingClientRect()
    const s = styleOf(el)
    return (r.width <= 2 && r.height <= 2) || s.clip === 'rect(0px, 0px, 0px, 0px)' || s.clipPath === 'inset(50%)'
  }
  const inViewport = (r) => r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw
  const scrolls = (value) => value === 'auto' || value === 'scroll'
  const clips = (value) => value === 'hidden' || value === 'clip'
  const floating = (el) => {
    for (let n = el; n && n !== root; n = n.parentElement) {
      const p = styleOf(n).position
      if (p === 'fixed' || p === 'sticky') return n
    }
    return null
  }
  const all = [...document.body.querySelectorAll('*')].filter((el) => visible(el) && !hiddenForSight(el))
  const interactive = all.filter((el) =>
    el.matches('button, a[href], input:not([type="hidden"]), textarea, select, [role="button"], [role="tab"], [role="menuitem"], [role="switch"], [role="checkbox"], [contenteditable="true"]'),
  )
  const fields = all.filter((el) => el.matches('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable="true"]'))

  const tallBy = root.scrollHeight - vh
  const innerScroller = all.find((el) => {
    const s = styleOf(el)
    return scrolls(s.overflowY) && el.scrollHeight > el.clientHeight + 1 && el.clientHeight >= vh * 0.5
  })
  if (tallBy > 1 && (tallBy <= SMALL_OVERFLOW || innerScroller)) {
    const why = innerScroller
      ? `while ${describe(innerScroller)} scrolls on its own, so the page has two scrollbars`
      : 'the overflow stays the same at any window height, so a height is computed from the window without what sits above it'
    findings.push({ kind: 'page-taller-than-window', element: 'the page', detail: `the page is ${tallBy} px taller than the ${vh} px window; ${why}`, box: null, confirm: { overflow: tallBy, twoScrollbars: Boolean(innerScroller) } })
  }
  const wideBy = root.scrollWidth - vw
  if (wideBy > 1) {
    const offenders = all
      .filter((el) => el.getBoundingClientRect().right > vw + 1 && !floating(el))
      .filter((el, _, list) => !list.some((other) => other !== el && other.contains(el)))
      .slice(0, 3)
    add('page-wider-than-window', offenders[0] || root, `the page is ${wideBy} px wider than the ${vw} px window; widest: ${offenders.map(describe).join(', ') || 'unknown'}`, null)
  }

  for (const el of all) {
    const hasOwnText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())
    if (!hasOwnText && !el.matches('button, a[href], input, textarea, select, th, td')) continue
    const range = document.createRange()
    range.selectNodeContents(el)
    const r = hasOwnText ? range.getBoundingClientRect() : el.getBoundingClientRect()
    for (let p = el.parentElement; p && p !== root; p = p.parentElement) {
      const s = styleOf(p)
      const clipX = clips(s.overflowX)
      const clipY = clips(s.overflowY)
      if (!clipX && !clipY) {
        if (scrolls(s.overflowX) || scrolls(s.overflowY)) break
        continue
      }
      if (s.textOverflow === 'ellipsis' || styleOf(el).textOverflow === 'ellipsis') break
      const pr = p.getBoundingClientRect()
      const overX = clipX ? Math.max(r.right - pr.right, pr.left - r.left) : 0
      const overY = clipY ? Math.max(r.bottom - pr.bottom, pr.top - r.top) : 0
      const partlyInside = r.right > pr.left && r.left < pr.right && r.bottom > pr.top && r.top < pr.bottom
      if (partlyInside && Math.max(overX, overY) > EDGE && r.width > 8 && r.height > 8) {
        add('content-cut-off', el, `${Math.round(Math.max(overX, overY))} px of it is cut off by ${describe(p)}, which does not scroll`, r)
      }
      break
    }
  }

  const sidewaysScroller = (el) => {
    for (let n = el.parentElement; n && n !== root; n = n.parentElement) {
      if (scrolls(styleOf(n).overflowX) && n.scrollWidth > n.clientWidth + 1) return n
    }
    return null
  }
  const coverOf = (el) => {
    const r = el.getBoundingClientRect()
    if (!inViewport(r)) return null
    const points = [
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + Math.min(6, r.width / 2), r.top + r.height / 2],
      [r.right - Math.min(6, r.width / 2), r.top + r.height / 2],
    ].filter(([x, y]) => x >= 0 && y >= 0 && x < vw && y < vh)
    for (const [x, y] of points) {
      const top = document.elementFromPoint(x, y)
      if (!top || top === el || el.contains(top) || top.contains(el)) continue
      const label = top.closest('label')
      if (label && (label.contains(el) || label.htmlFor === el.id)) continue
      const lid = floating(top)
      if (!lid || lid.contains(el) || styleOf(top).pointerEvents === 'none' || lid.closest(SANDBOX_CHROME)) continue
      const sideways = sidewaysScroller(lid)
      if (sideways && sideways.contains(el)) continue
      return lid
    }
    return null
  }
  const cannotScrollAway = (lid, atEnd) => {
    const lr = lid.getBoundingClientRect()
    if (lr.height > vh * 0.8) return true
    const lower = lr.top + lr.height / 2 > vh / 2
    return atEnd ? lower : !lower
  }
  const checkCovered = (where, atEnd) => {
    const flagged = []
    for (const el of interactive) {
      const lid = coverOf(el)
      if (!lid || !cannotScrollAway(lid, atEnd)) continue
      flagged.push(el)
      add('covered-by-floating-element', el, `${where}, it sits under ${describe(lid)}`, el.getBoundingClientRect())
    }
    for (const el of all) {
      if (el.children.length || !el.innerText || !el.innerText.trim() || floating(el)) continue
      if (flagged.some((f) => f === el || f.contains(el))) continue
      const lid = coverOf(el)
      if (lid && cannotScrollAway(lid, atEnd)) add('covered-by-floating-element', el, `${where}, this text sits under ${describe(lid)}`, el.getBoundingClientRect())
    }
  }
  checkCovered('with the page at the top', false)
  const scrollers = [root, ...all.filter((el) => scrolls(styleOf(el).overflowY) && el.scrollHeight > el.clientHeight + 1)]
  const before = scrollers.map((el) => el.scrollTop)
  scrollers.forEach((el) => { el.scrollTop = el.scrollHeight })
  checkCovered('with the page scrolled to its end', true)
  scrollers.forEach((el, i) => { el.scrollTop = before[i] })

  const panelOf = (el) => el.closest('[role="dialog"], dialog, aside, [data-side-panel]') || null
  for (const el of fields) {
    const r = el.getBoundingClientRect()
    if (!inViewport(r)) continue
    const edges = []
    if (vh - r.bottom < EDGE && vh - r.bottom > -1) edges.push('the bottom of the window')
    if (r.left < EDGE) edges.push('the left of the window')
    if (vw - r.right < EDGE) edges.push('the right of the window')
    const panel = panelOf(el)
    if (panel) {
      const pr = panel.getBoundingClientRect()
      if (pr.bottom - r.bottom < EDGE && pr.bottom - r.bottom > -1) edges.push(`the bottom of ${describe(panel)}`)
      if (r.left - pr.left < EDGE && pr.width - r.width > 2 * EDGE) edges.push(`the left of ${describe(panel)}`)
      if (pr.right - r.right < EDGE && pr.width - r.width > 2 * EDGE) edges.push(`the right of ${describe(panel)}`)
    }
    if (edges.length) add('glued-to-edge', el, `no space between it and ${edges.join(' and ')}`, r)
  }

  for (const el of interactive) {
    if (el.matches('input, textarea, select, [contenteditable="true"]')) continue
    const r = el.getBoundingClientRect()
    if (!inViewport(r)) continue
    const inlineLink =
      el.matches('a') &&
      styleOf(el).display.startsWith('inline') &&
      el.parentElement &&
      [...el.parentElement.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())
    if (inlineLink) continue
    const hit = [el, ...el.querySelectorAll('*')].reduce(
      (m, n) => {
        const nr = n.getBoundingClientRect()
        return { w: Math.max(m.w, nr.width), h: Math.max(m.h, nr.height) }
      },
      { w: 0, h: 0 },
    )
    if (Math.min(hit.w, hit.h) < MIN_TARGET && Math.max(hit.w, hit.h) < MAX_SMALL_TARGET) {
      add('small-click-target', el, `${Math.round(hit.w)} x ${Math.round(hit.h)} px, under ${MIN_TARGET} px`, r)
    }
  }

  for (const el of all) {
    const s = styleOf(el)
    if (s.textOverflow !== 'ellipsis' || el.scrollWidth <= el.clientWidth + 1) continue
    const tooltipStates = ['closed', 'delayed-open', 'instant-open']
    const explained =
      [el, ...el.querySelectorAll('*')].some((n) => n.getAttribute('title')) ||
      el.closest('[title], [aria-describedby], [data-tooltip]') ||
      [el, el.parentElement].some((n) => n && tooltipStates.includes(n.getAttribute('data-state')))
    if (!explained) add('cut-text-not-readable', el, 'the text ends in an ellipsis and nothing shows the full value on hover', el.getBoundingClientRect())
  }

  return findings
}
