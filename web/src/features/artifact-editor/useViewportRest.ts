import { useLayoutEffect, useState, type RefObject } from 'react'

const MIN_HEIGHT = 420

export function useViewportRest(ref: RefObject<HTMLElement | null>): string | undefined {
  const [top, setTop] = useState<number | undefined>(undefined)
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current
      if (!el) return
      setTop(el.getBoundingClientRect().top + window.scrollY)
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [ref])
  return top === undefined ? undefined : `max(${MIN_HEIGHT}px, calc(100dvh - ${top}px))`
}
