import { useEffect, type RefObject } from 'react'
import { CONTENT_SCROLL_EVENT, contentScrollY, isTextField, nextHidden } from './hideOnScroll'

const NARROW = '(max-width: 1024px)'
const OPEN_POPUP = '[aria-haspopup][aria-expanded="true"]'
const CONTENT = {}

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

    const report = (source: object, y: number) => {
      const previous = last.get(source) ?? 0
      last.set(source, y)
      show(held() ? false : nextHidden(hidden, previous, y))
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
      if (y !== null) report(CONTENT, y)
    }

    const onFocus = () => {
      if (held()) show(false)
    }

    const onNarrow = () => show(false)

    document.addEventListener('scroll', onScroll, { capture: true, passive: true })
    window.addEventListener(CONTENT_SCROLL_EVENT, onContent)
    document.addEventListener('focusin', onFocus)
    narrow.addEventListener('change', onNarrow)
    return () => {
      document.removeEventListener('scroll', onScroll, { capture: true })
      window.removeEventListener(CONTENT_SCROLL_EVENT, onContent)
      document.removeEventListener('focusin', onFocus)
      narrow.removeEventListener('change', onNarrow)
      show(false)
    }
  }, [railRef, place])
}
