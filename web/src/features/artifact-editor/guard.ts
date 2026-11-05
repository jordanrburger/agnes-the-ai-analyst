import { codeSpans, inlineMathSpans } from './math'
import { consumeAt } from './opaque'

export const REFUSAL_HTML =
  'This document uses HTML inside its text, which the editor cannot keep safely.'
export const REFUSAL_ENTITY =
  'This document writes special characters as codes (such as &copy;), which the editor cannot keep safely.'
export const REFUSAL_FOOTNOTE = 'This document has footnotes, which the editor cannot keep safely.'
export const REFUSAL_SIZE = 'This document is too long for the editor to open safely.'
export const MAX_SCAN_BYTES = 1024 * 1024
export const REFUSAL_ROUND_TRIP =
  'The editor cannot open this document without changing how it reads.'

const FENCE = /^[ \t>]*(`{3,}|~{3,})(.*)$/
const AUTOLINK = /<(?:[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*|[^\s@<>]+@[^\s@<>]+)>/g
const HTML_TAG = /<\/?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?\/?>|<!--|<![A-Za-z]|<\?/
const ENTITY = /&(?!(?:amp|lt|gt);)(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);/
const FOOTNOTE_DEFINITION = /^[ \t]{0,3}\[\^[^\]\s]+\]:/m
const BLANK = /^[ \t]*$/

function mergeRanges(ranges: [number, number][]): [number, number][] {
  const sorted = [...ranges].sort((x, y) => x[0] - y[0])
  const merged: [number, number][] = []
  for (const [from, to] of sorted) {
    const last = merged[merged.length - 1]
    if (last && from <= last[1]) last[1] = Math.max(last[1], to)
    else merged.push([from, to])
  }
  return merged
}

function protectedRanges(unit: string): [number, number][] {
  const code = codeSpans(unit)
  const math = inlineMathSpans(unit).map((span): [number, number] => [span.from, span.to])
  return mergeRanges([...code, ...math])
}

function withoutCodeAndMath(unit: string): string {
  let result = ''
  let last = 0
  for (const [from, to] of protectedRanges(unit)) {
    result += `${unit.slice(last, from)} `
    last = to
  }
  return result + unit.slice(last)
}

function isClosingFence(line: string, mark: string, length: number): boolean {
  const match = FENCE.exec(line)
  if (!match) return false
  const fence = match[1] ?? ''
  return fence[0] === mark && fence.length >= length && BLANK.test(match[2] ?? '')
}

interface Segment {
  from: number
  to: number
  prose: boolean
}

function segmentsOf(lines: readonly string[]): Segment[] {
  const segments: Segment[] = []
  let i = 0
  let afterBlank = true
  while (i < lines.length) {
    const line = lines[i] ?? ''
    const opaque = consumeAt(lines, i, afterBlank)
    if (opaque) {
      const to = Math.min(i + opaque.lines, lines.length)
      segments.push({ from: i, to, prose: false })
      i += opaque.lines
      afterBlank = false
      continue
    }
    const fence = FENCE.exec(line)
    if (fence) {
      const mark = (fence[1] ?? '`')[0] ?? '`'
      const length = (fence[1] ?? '').length
      if (!(mark === '`' && (fence[2] ?? '').includes('`'))) {
        let end = i + 1
        while (end < lines.length && !isClosingFence(lines[end] ?? '', mark, length)) end += 1
        segments.push({ from: i, to: Math.min(end + 1, lines.length), prose: false })
        i = end + 1
        afterBlank = false
        continue
      }
    }
    segments.push({ from: i, to: i + 1, prose: true })
    afterBlank = BLANK.test(line)
    i += 1
  }
  return segments
}

export function mapProseLines(
  body: string,
  fn: (line: string) => string,
  onKept: () => void = () => undefined,
): string {
  const lines = body.split('\n')
  const out: string[] = []
  for (const { from, to, prose } of segmentsOf(lines)) {
    if (prose) {
      out.push(fn(lines[from] ?? ''))
      continue
    }
    for (let at = from; at < to; at += 1) out.push(lines[at] ?? '')
    onKept()
  }
  return out.join('\n')
}

const DROP = '\u0000drop'

export function collapseBlankRuns(markdown: string): string {
  let previousBlank = false
  const mapped = mapProseLines(
    markdown,
    (line) => {
      if (!BLANK.test(line)) {
        previousBlank = false
        return line
      }
      const drop = previousBlank
      previousBlank = true
      return drop ? DROP : line
    },
    () => {
      previousBlank = false
    },
  )
  return mapped
    .split('\n')
    .filter((line) => line !== DROP)
    .join('\n')
}

export function proseOf(body: string): string {
  const prose: string[] = []
  mapProseLines(body, (line) => {
    prose.push(line)
    return line
  })
  return prose.join('\n')
}

function tidyText(text: string): string {
  return text
    .replace(/&amp;(?!#?[A-Za-z0-9]+;)/g, '&')
    .replace(/&lt;(?![A-Za-z/!?])/g, '<')
    .replace(/(?<=[A-Za-z0-9])\\_(?=[A-Za-z0-9])/g, '_')
}

function tidyUnit(unit: string): string {
  let result = ''
  let last = 0
  for (const [from, to] of protectedRanges(unit)) {
    result += tidyText(unit.slice(last, from)) + unit.slice(from, to)
    last = to
  }
  return result + tidyText(unit.slice(last))
}

export function tidyProse(markdown: string): string {
  const lines = markdown.split('\n')
  const out = [...lines]
  for (const { from, to, prose } of segmentsOf(lines)) {
    if (!prose || BLANK.test(lines[from] ?? '')) continue
    out[from] = lines[from] ?? ''
    void to
  }
  let at = 0
  const flags = Array.from({ length: lines.length }, () => false)
  for (const { from, prose } of segmentsOf(lines)) flags[from] = prose
  while (at < lines.length) {
    if (!flags[at] || BLANK.test(lines[at] ?? '')) {
      at += 1
      continue
    }
    let end = at
    while (end < lines.length && flags[end] && !BLANK.test(lines[end] ?? '')) end += 1
    const tidy = tidyUnit(lines.slice(at, end).join('\n')).split('\n')
    tidy.forEach((line, offset) => {
      out[at + offset] = line
    })
    at = end
  }
  return out.join('\n')
}

export function findRefusal(body: string): string | null {
  if (body.length > MAX_SCAN_BYTES / 3 && new TextEncoder().encode(body).length > MAX_SCAN_BYTES)
    return REFUSAL_SIZE
  const text = proseOf(body)
    .split(/\n[ \t]*\n/)
    .map(withoutCodeAndMath)
    .join('\n\n')
    .replace(/\\[<&]/g, ' ')
  if (HTML_TAG.test(text.replace(AUTOLINK, ' '))) return REFUSAL_HTML
  if (ENTITY.test(text)) return REFUSAL_ENTITY
  if (FOOTNOTE_DEFINITION.test(text)) return REFUSAL_FOOTNOTE
  return null
}
