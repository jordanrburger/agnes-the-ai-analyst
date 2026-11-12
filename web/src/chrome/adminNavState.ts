import { useEffect, type RefObject } from 'react'

const SECTIONS_KEY = 'agnes.adminNav.sections'
const SCROLL_KEY = 'agnes.adminNav.scrollTop'

export function storedOpenGroup(): string | null {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(SECTIONS_KEY) ?? '{}')
    if (!parsed || typeof parsed !== 'object') return null
    return Object.entries(parsed).find(([, open]) => open === true)?.[0] ?? null
  } catch {
    return null
  }
}

export function rememberGroup(key: string, open: boolean) {
  try {
    localStorage.setItem(SECTIONS_KEY, JSON.stringify({ [key]: open }))
  } catch {
    return
  }
}

export function useAdminNavScroll(
  scroller: RefObject<HTMLDivElement | null>,
  openGroup: string | null,
) {
  useEffect(() => {
    const area = scroller.current
    if (!area) return
    try {
      const saved = parseInt(sessionStorage.getItem(SCROLL_KEY) ?? '0', 10)
      if (saved > 0 && area.scrollHeight > area.clientHeight) area.scrollTop = saved
    } catch {
      area.scrollTop = 0
    }
  }, [scroller])

  useEffect(() => {
    const area = scroller.current
    if (!area) return
    const sync = () => {
      area.classList.toggle('is-fade-top', area.scrollTop > 2)
      area.classList.toggle(
        'is-fade-bottom',
        area.scrollTop + area.clientHeight < area.scrollHeight - 2,
      )
    }
    const persist = () => {
      sync()
      try {
        sessionStorage.setItem(SCROLL_KEY, String(area.scrollTop))
      } catch {
        return
      }
    }
    sync()
    area.addEventListener('scroll', persist, { passive: true })
    window.addEventListener('resize', sync)
    return () => {
      area.removeEventListener('scroll', persist)
      window.removeEventListener('resize', sync)
    }
  }, [scroller, openGroup])
}
