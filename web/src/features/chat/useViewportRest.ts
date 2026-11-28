import { useLayoutEffect, useRef, useState } from 'react'

const MIN_HEIGHT = 384

export const useViewportRest = (minHeight = MIN_HEIGHT) => {
  const ref = useRef<HTMLDivElement | null>(null)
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
  }, [])
  const height = top === undefined ? undefined : `max(${minHeight}px, calc(100dvh - ${top}px))`
  return { ref, height }
}
