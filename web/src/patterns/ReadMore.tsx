import { ButtonInline } from '@keboola/design'
import { ChevronDownIcon } from '@keboola/design/icons'
import { useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'

const READ_MORE_FADE_START = 0.55

export function focusedBelowClip(
  clip: HTMLElement,
  target: Element,
  clear: number = clip.clientHeight,
): boolean {
  const bottom =
    target.getBoundingClientRect().bottom - clip.getBoundingClientRect().top + clip.scrollTop
  return bottom > clear
}

export interface ReadMoreProps {
  lines?: number
  children: ReactNode
}

export function ReadMore({ lines = 4, children }: ReadMoreProps) {
  const id = useId()
  const body = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [overflows, setOverflows] = useState(false)

  useLayoutEffect(() => {
    const el = body.current
    if (!el || open) return
    const check = () => setOverflows(el.scrollHeight > el.clientHeight + 1)
    check()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(check)
    observer.observe(el)
    return () => observer.disconnect()
  }, [open, lines])

  const clamped = !open && overflows
  return (
    <div className="read-more">
      <div
        ref={body}
        id={id}
        className="read-more__body"
        data-open={open ? 'true' : 'false'}
        data-clamped={clamped ? 'true' : 'false'}
        style={{ '--read-more-lines': lines } as CSSProperties}
        onFocus={(event) => {
          const el = body.current
          if (
            !clamped ||
            !el ||
            !focusedBelowClip(el, event.target, el.clientHeight * READ_MORE_FADE_START)
          )
            return
          el.scrollTop = 0
          setOpen(true)
          const target = event.target
          requestAnimationFrame(() => target.scrollIntoView({ block: 'nearest' }))
        }}
      >
        {children}
      </div>
      {(overflows || open) && (
        <ButtonInline
          className="read-more__toggle"
          color="muted"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          {open ? 'Show less' : 'Read more'}
          <ChevronDownIcon className="read-more__chevron" data-open={open} aria-hidden="true" />
        </ButtonInline>
      )}
    </div>
  )
}
