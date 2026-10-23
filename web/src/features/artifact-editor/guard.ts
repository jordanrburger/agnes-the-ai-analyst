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

function codeSpans(text: string): [number, number][] {
  const runs: [number, number][] = []
  let i = 0
  while (i < text.length) {
    if (text[i] !== '`') {
      i += 1
      continue
    }
    let j = i
    while (text[j] === '`') j += 1
    runs.push([i, j - i])
    i = j
  }
  const byLength = new Map<number, number[]>()
  runs.forEach(([, length], index) => {
    const same = byLength.get(length)
    if (same) same.push(index)
    else byLength.set(length, [index])
  })
  const cursor = new Map<number, number>()
  const spans: [number, number][] = []
  let k = 0
  while (k < runs.length) {
    const [start, length] = runs[k] as [number, number]
    const same = byLength.get(length) as number[]
    let at = cursor.get(length) ?? 0
    while (at < same.length && (same[at] as number) <= k) at += 1
    cursor.set(length, at)
    if (at >= same.length) {
      k += 1
      continue
    }
    const closer = same[at] as number
    spans.push([start, (runs[closer] as [number, number])[0] + length])
    k = closer + 1
  }
  return spans
}

function withoutCodeSpans(text: string): string {
  let result = ''
  let last = 0
  for (const [from, to] of codeSpans(text)) {
    result += `${text.slice(last, from)} `
    last = to
  }
  return result + text.slice(last)
}

function isClosingFence(line: string, mark: string, length: number): boolean {
  const match = FENCE.exec(line)
  if (!match) return false
  const fence = match[1] ?? ''
  return fence[0] === mark && fence.length >= length && BLANK.test(match[2] ?? '')
}

export function mapProseLines(
  body: string,
  fn: (line: string) => string,
  onKept: () => void = () => undefined,
): string {
  const lines = body.split('\n')
  const out: string[] = []
  let i = 0
  let afterBlank = true
  const keep = (from: number, to: number) => {
    for (let at = from; at < to && at < lines.length; at += 1) out.push(lines[at] ?? '')
    onKept()
  }
  while (i < lines.length) {
    const line = lines[i] ?? ''
    const opaque = consumeAt(lines, i, afterBlank)
    if (opaque) {
      keep(i, i + opaque.lines)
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
        keep(i, end + 1)
        i = end + 1
        afterBlank = false
        continue
      }
    }
    out.push(fn(line))
    afterBlank = BLANK.test(line)
    i += 1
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

function outsideCodeSpans(line: string, fn: (text: string) => string): string {
  let result = ''
  let last = 0
  for (const [from, to] of codeSpans(line)) {
    result += fn(line.slice(last, from)) + line.slice(from, to)
    last = to
  }
  return result + fn(line.slice(last))
}

export function tidyProse(markdown: string): string {
  return mapProseLines(markdown, (line) =>
    outsideCodeSpans(line, (text) =>
      text
        .replace(/&amp;(?!#?[A-Za-z0-9]+;)/g, '&')
        .replace(/&lt;(?![A-Za-z/!?])/g, '<')
        .replace(/(?<=[A-Za-z0-9])\\_(?=[A-Za-z0-9])/g, '_'),
    ),
  )
}

export function findRefusal(body: string): string | null {
  if (body.length > MAX_SCAN_BYTES / 3 && new TextEncoder().encode(body).length > MAX_SCAN_BYTES)
    return REFUSAL_SIZE
  const text = proseOf(body)
    .split(/\n[ \t]*\n/)
    .map(withoutCodeSpans)
    .join('\n\n')
    .replace(/\\[<&]/g, ' ')
  if (HTML_TAG.test(text.replace(AUTOLINK, ' '))) return REFUSAL_HTML
  if (ENTITY.test(text)) return REFUSAL_ENTITY
  if (FOOTNOTE_DEFINITION.test(text)) return REFUSAL_FOOTNOTE
  return null
}
