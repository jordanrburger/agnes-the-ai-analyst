import { useEffect, useRef, useState } from 'react'

export function useSeen<T extends Element>() {
  const ref = useRef<T | null>(null)
  const [seen, setSeen] = useState(typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const el = ref.current
    if (seen || !el) return
    const watch = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setSeen(true)
    })
    watch.observe(el)
    return () => watch.disconnect()
  }, [seen])
  return { ref, seen }
}
