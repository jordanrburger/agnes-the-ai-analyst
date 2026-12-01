import { useEffect, type RefObject } from 'react'

const KEY = 'agnes.rail.tab.top'

function nextFrame(fn: () => void) {
  let done = false
  const run = () => {
    if (done) return
    done = true
    fn()
  }
  requestAnimationFrame(run)
  window.setTimeout(run, 50)
}

function storedTop(): string | null {
  try {
    return sessionStorage.getItem(KEY)
  } catch {
    return null
  }
}

export function fullyVisibleWithin(item: Element, rail: Element): boolean {
  const box = item.getBoundingClientRect()
  for (let el = item.parentElement; el && el !== rail; el = el.parentElement) {
    const style = getComputedStyle(el)
    const overflow = style.overflowY
    if (overflow !== 'auto' && overflow !== 'scroll' && overflow !== 'hidden') continue
    const area = el.getBoundingClientRect()
    const covered = Number.parseFloat(style.scrollPaddingTop) || 0
    if (box.top < area.top + covered - 1 || box.bottom > area.bottom + 1) return false
  }
  return true
}

function shown(el: Element) {
  const box = el.getBoundingClientRect()
  return box.height > 0 && box.width > 0
}

export function useRailTab(
  railRef: RefObject<HTMLElement | null>,
  tabRef: RefObject<HTMLSpanElement | null>,
) {
  useEffect(() => {
    const rail = railRef.current
    const tab = tabRef.current
    if (!rail || !tab) return
    const root = document.documentElement
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
    const wide = window.matchMedia('(min-width: 1025px)')

    const enabled = () =>
      root.dataset.look === 'next' && root.dataset.uiLayout === 'rail' && wide.matches

    const current = (): HTMLElement | null => {
      for (const pick of rail.querySelectorAll<HTMLElement>(
        '.rail-history li.is-active > a, a.rail-i.on, button.rail-i.on[data-app-menu-trigger]',
      )) {
        if (shown(pick)) return pick
      }
      return null
    }

    const edgeOf = (railBox: DOMRect) => {
      const panel = document.querySelector('.shell-frame--panel')
      return panel ? panel.getBoundingClientRect().left : railBox.right
    }

    const place = (animate: boolean) => {
      const item = current()
      if (!enabled() || !item || item.offsetParent === null || !fullyVisibleWithin(item, rail)) {
        tab.hidden = true
        rail.classList.remove('has-rail-tab')
        return
      }
      const railBox = rail.getBoundingClientRect()
      const box = item.getBoundingClientRect()
      const top = box.top - railBox.top
      tab.hidden = false
      rail.classList.add('has-rail-tab')
      tab.classList.toggle('is-gliding', animate && !reduced.matches)
      tab.style.left = `${box.left - railBox.left}px`
      tab.style.width = `${edgeOf(railBox) - box.left + 1}px`
      tab.style.height = `${box.height}px`
      tab.style.transform = `translateY(${top}px)`
      try {
        sessionStorage.setItem(KEY, String(top))
      } catch {
        return
      }
    }

    let pendingGlide = false
    let alive = true
    const schedule = (animate: boolean) => {
      pendingGlide = pendingGlide || animate
      nextFrame(() => {
        if (!alive) return
        const glide = pendingGlide
        pendingGlide = false
        place(glide)
      })
    }

    const previous = storedTop()
    const first = current()
    if (previous !== null && enabled() && !reduced.matches && first) {
      const railBox = rail.getBoundingClientRect()
      const box = first.getBoundingClientRect()
      tab.style.transform = `translateY(${previous}px)`
      tab.style.left = `${box.left - railBox.left}px`
      tab.style.width = `${edgeOf(railBox) - box.left + 1}px`
      tab.style.height = `${box.height}px`
      nextFrame(() => schedule(true))
    } else {
      place(false)
    }

    const railObserver = new MutationObserver((records) => {
      if (records.some((r) => r.target !== tab && r.target !== rail)) schedule(true)
    })
    railObserver.observe(rail, {
      subtree: true,
      attributes: true,
      attributeFilter: ['class', 'aria-current'],
    })
    const rootObserver = new MutationObserver(() => schedule(false))
    rootObserver.observe(root, { attributes: true, attributeFilter: ['data-look', 'data-theme'] })
    const onResize = () => schedule(false)
    const onScroll = () => schedule(false)
    window.addEventListener('resize', onResize)
    rail.addEventListener('scroll', onScroll, true)
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(onResize)
    resize?.observe(rail)
    return () => {
      alive = false
      railObserver.disconnect()
      rootObserver.disconnect()
      resize?.disconnect()
      window.removeEventListener('resize', onResize)
      rail.removeEventListener('scroll', onScroll, true)
    }
  }, [railRef, tabRef])
}
