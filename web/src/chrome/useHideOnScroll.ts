import { useEffect, type RefObject } from 'react'
import { CONTENT_SCROLL_EVENT, contentScrollY, isTextField, nextHidden } from './hideOnScroll'

const NARROW = '(max-width: 1024px)'
const OPEN_POPUP = '[aria-haspopup][aria-expanded="true"]'
const CONTENT = {}
const INTENT_MS = 1500
const INTENT_EVENTS = ['wheel', 'touchstart', 'touchmove', 'keydown', 'pointerdown'] as const

export const useHideOnScroll = (railRef: RefObject<HTMLElement | null>, place: string) => {
  useEffect(() => {
    const narrow = window.matchMedia(NARROW)
    const root = document.documentElement
    const last = new WeakMap<object, number>()
    let hidden = false

    const show = (next: boolean) => {
      if (next === hidden) return
      hidden = next
      if (next) root.dataset.chromeHidden = 'true'
      else delete root.dataset.chromeHidden
    }

    const held = () => {
      const rail = railRef.current
      const active = document.activeElement
      return (
        !narrow.matches ||
        !!rail?.classList.contains('is-nav-open') ||
        !!rail?.querySelector(OPEN_POPUP) ||
        !!document.querySelector('dialog[open]') ||
        !!document.querySelector('.view-as-banner') ||
        isTextField(active) ||
        (!!rail && !!active && rail.contains(active))
      )
    }

    let intent = Number.NEGATIVE_INFINITY
    const onIntent = () => {
      intent = performance.now()
    }

    const report = (
      source: object,
      y: number,
      byPerson = performance.now() - intent < INTENT_MS,
    ) => {
      const previous = last.get(source) ?? 0
      last.set(source, y)
      if (held()) show(false)
      else if (byPerson) show(nextHidden(hidden, previous, y))
    }

    const onScroll = (event: Event) => {
      const target = event.target
      if (target === document) {
        report(document, window.scrollY)
        return
      }
      if (!(target instanceof HTMLElement) || railRef.current?.contains(target)) return
      report(target, target.scrollTop)
    }

    const onContent = (event: Event) => {
      const y = contentScrollY(event)
      if (y !== null) report(CONTENT, y, true)
    }

    const onFocus = () => {
      if (held()) show(false)
    }

    const onNarrow = () => show(false)

    document.addEventListener('scroll', onScroll, { capture: true, passive: true })
    for (const type of INTENT_EVENTS)
      window.addEventListener(type, onIntent, { capture: true, passive: true })
    window.addEventListener(CONTENT_SCROLL_EVENT, onContent)
    document.addEventListener('focusin', onFocus)
    narrow.addEventListener('change', onNarrow)
    return () => {
      document.removeEventListener('scroll', onScroll, { capture: true })
      for (const type of INTENT_EVENTS)
        window.removeEventListener(type, onIntent, { capture: true })
      window.removeEventListener(CONTENT_SCROLL_EVENT, onContent)
      document.removeEventListener('focusin', onFocus)
      narrow.removeEventListener('change', onNarrow)
      show(false)
    }
  }, [railRef, place])
}
