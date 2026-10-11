import { ButtonInline } from '@keboola/design'
import { useId, useLayoutEffect, useRef, useState } from 'react'

export interface CodeBlockProps {
  code: string
  label: string
  id?: string
}

export function CodeBlock({ code, label, id }: CodeBlockProps) {
  const ref = useRef<HTMLPreElement>(null)
  const [moreRight, setMoreRight] = useState(false)
  const [scrollable, setScrollable] = useState(false)
  const [tall, setTall] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [shownCode, setShownCode] = useState(code)
  const autoId = useId()
  const preId = id ?? autoId
  const lines = code.split('\n').length
  if (shownCode !== code) {
    setShownCode(code)
    setExpanded(false)
  }

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const check = () => {
      setScrollable(el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)
      setMoreRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 1)
      if (!expanded) setTall(el.scrollHeight > el.clientHeight + 1)
    }
    check()
    el.addEventListener('scroll', check, { passive: true })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(check)
    observer?.observe(el)
    return () => {
      el.removeEventListener('scroll', check)
      observer?.disconnect()
    }
  }, [code, expanded])

  return (
    <div className="pattern-code-wrap">
      <div
        className="pattern-code"
        data-more-right={moreRight ? 'true' : 'false'}
        data-clamped={tall && !expanded ? 'true' : 'false'}
      >
        <pre
          ref={ref}
          id={preId}
          className="pattern-code__pre"
          data-expanded={expanded ? 'true' : 'false'}
          role="region"
          aria-label={label}
          tabIndex={scrollable ? 0 : undefined}
        >
          <code>{code}</code>
        </pre>
      </div>
      {tall && (
        <ButtonInline
          color="muted"
          aria-expanded={expanded}
          aria-controls={preId}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? 'Show less' : `Show all ${lines} lines`}
        </ButtonInline>
      )}
    </div>
  )
}
