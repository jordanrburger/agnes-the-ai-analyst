import { useLayoutEffect, useRef, useState } from 'react'

const MIN_HEIGHT = 384

export const useViewportRest = (minHeight = MIN_HEIGHT) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [height, setHeight] = useState<number | undefined>(undefined)
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current
      if (!el) return
      const top = el.getBoundingClientRect().top + window.scrollY
      setHeight(Math.max(minHeight, window.innerHeight - top))
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [minHeight])
  return { ref, height }
}
