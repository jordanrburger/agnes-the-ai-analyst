import { useEffect, useRef, useState } from 'react'
import { LoadMore } from '../notifications/LoadMore'

export function LoadMoreOnScroll({
  busy,
  auto = true,
  onLoad,
}: {
  busy: boolean
  auto?: boolean
  onLoad: () => void
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const [inView, setInView] = useState(false)
  const latestLoad = useRef(onLoad)
  latestLoad.current = onLoad
  useEffect(() => {
    const el = ref.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      (entries) => setInView(entries.some((entry) => entry.isIntersecting)),
      { rootMargin: '400px 0px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  useEffect(() => {
    if (inView && auto && !busy) latestLoad.current()
  }, [inView, auto, busy])
  return (
    <div ref={ref}>
      <LoadMore busy={busy} onClick={onLoad} />
    </div>
  )
}
