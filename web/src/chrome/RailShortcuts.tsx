import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'

export function RailShortcuts({ children, place }: { children: ReactNode; place: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [edge, setEdge] = useState({ scrolled: false, more: false })
  const sync = useCallback(() => {
    const area = ref.current
    if (!area) return
    const max = area.scrollHeight - area.clientHeight
    const next = { scrolled: area.scrollTop > 1, more: max > 1 && area.scrollTop < max - 1 }
    setEdge((was) => (was.scrolled === next.scrolled && was.more === next.more ? was : next))
  }, [])
  const shownFor = useRef<string | null>(null)
  useEffect(() => {
    const current = ref.current?.querySelector<HTMLElement>('[aria-current="page"]')
    if (!current) return
    const key = `${place}|${current.getAttribute('href') ?? current.textContent ?? ''}`
    if (shownFor.current === key) return
    shownFor.current = key
    current.scrollIntoView?.({ block: 'nearest' })
  })
  useEffect(() => {
    const area = ref.current
    if (!area || typeof ResizeObserver !== 'function') return
    const observer = new ResizeObserver(sync)
    observer.observe(area)
    for (const child of Array.from(area.children)) observer.observe(child)
    sync()
    return () => observer.disconnect()
  }, [sync, children])
  return (
    <div
      ref={ref}
      onScroll={sync}
      className={[
        'rail-app-shortcuts',
        edge.scrolled ? 'is-scrolled' : '',
        edge.more ? 'has-more' : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      {children}
    </div>
  )
}
