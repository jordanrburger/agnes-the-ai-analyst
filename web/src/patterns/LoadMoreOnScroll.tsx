import { Button } from '@keboola/design'
import { useEffect, useRef, useState } from 'react'

export interface LoadMoreOnScrollProps {
  busy: boolean
  auto?: boolean
  onLoad: () => void
}

export function LoadMoreOnScroll({ busy, auto = true, onLoad }: LoadMoreOnScrollProps) {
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
    <div ref={ref} className="index-load-more">
      <Button
        type="button"
        variant="secondary"
        size="small"
        aria-disabled={busy}
        onClick={() => {
          if (!busy) onLoad()
        }}
      >
        {busy ? 'Loading…' : 'Load more'}
      </Button>
    </div>
  )
}
