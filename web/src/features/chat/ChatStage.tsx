import { useLayoutEffect, useRef, type ReactNode } from 'react'

const FOOT = '--chat-foot-h'
const SCROLLBAR = '--chat-scrollbar-w'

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
    const scroller = () => root.querySelector<HTMLElement>('.chat-transcript')
    const measure = () => {
      const el = scroller()
      root.style.setProperty(FOOT, `${bottom.offsetHeight}px`)
      root.style.setProperty(SCROLLBAR, `${el ? el.offsetWidth - el.clientWidth : 0}px`)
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
      root.style.removeProperty(FOOT)
      root.style.removeProperty(SCROLLBAR)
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
