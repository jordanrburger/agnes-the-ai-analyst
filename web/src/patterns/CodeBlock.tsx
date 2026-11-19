import { ButtonInline } from '@keboola/design'
import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { inlineDiff, lineDiff } from './lineDiff'

export interface CodeBlockProps {
  code: string
  label: string
  id?: string
  compareTo?: string
  tooLarge?: string
  wrap?: boolean
}

const MARK = { same: '  ', added: '+ ', removed: '- ' } as const

function DiffCode({
  before,
  after,
  tooLarge,
}: {
  before: string
  after: string
  tooLarge: string
}) {
  const rows = useMemo(() => {
    const lines = lineDiff(before, after)
    return lines ? inlineDiff(lines) : null
  }, [before, after])
  if (!rows) return <code>{tooLarge}</code>
  return (
    <code>
      {rows.map((line, n) => (
        <span key={n} className="pattern-code__line" data-diff={line.kind}>
          {MARK[line.kind]}
          {line.parts
            ? line.parts.map((part, i) =>
                part.kind === 'same' ? (
                  part.text
                ) : (
                  <span key={i} className="pattern-code__word">
                    {part.text}
                  </span>
                ),
              )
            : line.text}
          {line.kind === 'added' ? (
            <span className="tw:sr-only"> (added)</span>
          ) : line.kind === 'removed' ? (
            <span className="tw:sr-only"> (removed)</span>
          ) : null}
          {'\n'}
        </span>
      ))}
    </code>
  )
}

export function CodeBlock({
  code,
  label,
  id,
  compareTo,
  tooLarge = 'Too many lines to compare here.',
  wrap = false,
}: CodeBlockProps) {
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
          data-wrap={wrap ? 'true' : 'false'}
          role="region"
          aria-label={label}
          tabIndex={scrollable ? 0 : undefined}
        >
          {compareTo === undefined ? (
            <code>{code}</code>
          ) : (
            <DiffCode before={compareTo} after={code} tooLarge={tooLarge} />
          )}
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
