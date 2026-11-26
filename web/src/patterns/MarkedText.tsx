import { Fragment, useEffect, useRef, type ReactNode } from 'react'
import './MarkedText.css'

interface Range {
  start: number
  end: number
}

const HEADING = /^#{1,6}\s+/

const piecesOf = (
  text: string,
  from: number,
  to: number,
  mark: Range | null,
  markRef: (node: HTMLElement | null) => void,
): ReactNode[] => {
  if (!mark || mark.end <= from || mark.start >= to) return [text.slice(from, to)]
  const start = Math.max(from, mark.start)
  const end = Math.min(to, mark.end)
  return [
    text.slice(from, start),
    <mark key="m" ref={start === mark.start ? markRef : undefined}>
      {text.slice(start, end)}
    </mark>,
    text.slice(end, to),
  ]
}

export function MarkedText({ text, mark }: { text: string; mark: Range | null }) {
  const marked = useRef<HTMLElement | null>(null)
  useEffect(() => {
    marked.current?.scrollIntoView({ block: 'nearest' })
  }, [mark?.start, text])
  const setMarked = (node: HTMLElement | null) => {
    if (node) marked.current = node
  }
  let offset = 0
  const lines = text.split('\n').map((line, index) => {
    const from = offset
    offset += line.length + 1
    const prefix = HEADING.exec(line)?.[0].length ?? 0
    const pieces = piecesOf(text, from + prefix, from + line.length, mark, setMarked)
    return (
      <Fragment key={index}>
        {index > 0 && '\n'}
        {prefix > 0 ? <span className="marked-text__heading">{pieces}</span> : pieces}
      </Fragment>
    )
  })
  return <div className="marked-text">{lines}</div>
}
