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

  useLayoutEffect(() => {
    const root = stage.current
    const bottom = foot.current
    if (!overlay || !root || !bottom || typeof ResizeObserver === 'undefined') return
    const host = root.parentElement ?? root
    const scroller = () => root.querySelector<HTMLElement>('.chat-transcript')
    const both = bothEdges()
    const measure = () => {
      const el = scroller()
      const gutters = el ? el.offsetWidth - el.clientWidth : 0
      host.style.setProperty(FOOT, `${bottom.offsetHeight}px`)
      host.style.setProperty(GUTTER_START, `${both ? gutters / 2 : 0}px`)
      host.style.setProperty(GUTTER_END, `${both ? gutters / 2 : gutters}px`)
    }
    measure()
    const observer = new ResizeObserver(measure)
    const watch = () => {
      observer.disconnect()
      observer.observe(bottom)
      observer.observe(root)
      const el = scroller()
      if (el) observer.observe(el)
      measure()
    }
    watch()
    const swaps = new MutationObserver(watch)
    swaps.observe(root, { childList: true })
    return () => {
      observer.disconnect()
      swaps.disconnect()
      host.style.removeProperty(FOOT)
      host.style.removeProperty(GUTTER_START)
      host.style.removeProperty(GUTTER_END)
    }
  }, [overlay])

  return (
    <div
      ref={stage}
      className="chat-stage tw:relative tw:flex tw:min-h-0 tw:flex-1 tw:flex-col"
      data-overlay={overlay ? '' : undefined}
    >
      {body}
      <div ref={foot} className="chat-stage__foot">
        {children}
      </div>
    </div>
  )
}
