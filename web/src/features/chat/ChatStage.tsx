import { useLayoutEffect, useRef, type ReactNode } from 'react'

const FOOT = '--chat-foot-h'
const GUTTER_START = '--chat-gutter-start'
const GUTTER_END = '--chat-gutter-end'

const bothEdges = () =>
  typeof CSS !== 'undefined' && CSS.supports('scrollbar-gutter', 'stable both-edges')

export const ChatStage = ({
  overlay,
  body,
  children,
}: {
  overlay: boolean
  body: ReactNode
  children: ReactNode
}) => {
  const stage = useRef<HTMLDivElement>(null)
  const foot = useRef<HTMLDivElement>(null)
  const probe = useRef<HTMLDivElement>(null)

  useLayoutEffect(() => {
    const root = stage.current
    const bottom = foot.current
    const ruler = probe.current
    if (!root || !bottom || !ruler) return
    const host = root.parentElement ?? root
    const both = bothEdges()
    const measure = () => {
      const gutters = ruler.offsetWidth - ruler.clientWidth
      host.style.setProperty(FOOT, `${bottom.offsetHeight}px`)
      host.style.setProperty(GUTTER_START, `${both ? gutters / 2 : 0}px`)
      host.style.setProperty(GUTTER_END, `${both ? gutters / 2 : gutters}px`)
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(bottom)
    observer.observe(root)
    return () => {
      observer.disconnect()
      host.style.removeProperty(FOOT)
      host.style.removeProperty(GUTTER_START)
      host.style.removeProperty(GUTTER_END)
    }
  }, [])

  return (
    <div
      ref={stage}
      className="chat-stage tw:relative tw:flex tw:min-h-0 tw:flex-1 tw:flex-col"
      data-overlay={overlay ? '' : undefined}
    >
      <div ref={probe} className="chat-stage__probe" aria-hidden="true" />
      {body}
      <div ref={foot} className="chat-stage__foot">
        {children}
      </div>
    </div>
  )
}
