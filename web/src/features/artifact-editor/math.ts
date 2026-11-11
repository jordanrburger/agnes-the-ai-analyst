export interface MathMatch {
  end: number
  display: boolean
}

export interface BlockMath {
  raw: string
  consumed: string
}

export interface MathSpan {
  from: number
  to: number
  display: boolean
}

export const MAX_FORMULA_CHARS = 4000

const WHITESPACE = /[\t\n\v\f\r    -   　]/
const DIGIT =
  /[\p{Nd}²³¹፩-፱᧚⁰⁴-⁹₀-₉①-⑨⑴-⑼⒈-⒐⓪⓵-⓽⓿❶-❾➀-➈➊-➒\u{10A40}-\u{10A43}\u{10E60}-\u{10E68}\u{11052}-\u{1105A}\u{1F100}-\u{1F10A}]/u
const UNIT_PREFIX = /^(?:[ \t]*(?:>[ \t]?)*)(?:#{1,6}[ \t]+|(?:[-*+]|\d+[.)])[ \t]+)?/

function codePointBefore(s: string, i: number): string {
  if (i <= 0) return ''
  const low = s.charCodeAt(i - 1)
  if (low >= 0xdc00 && low <= 0xdfff && i >= 2) {
    const high = s.charCodeAt(i - 2)
    if (high >= 0xd800 && high <= 0xdbff) return s.slice(i - 2, i)
  }
  return s[i - 1] ?? ''
}

function codePointAt(s: string, i: number): string {
  const point = s.codePointAt(i)
  return point === undefined ? '' : String.fromCodePoint(point)
}

function escapedAt(s: string, pos: number): boolean {
  let backslashes = 0
  for (let at = pos - 1; at >= 0 && s[at] === '\\'; at -= 1) backslashes += 1
  return backslashes % 2 === 1
}

function dollarMath(s: string, i: number, prev: string): MathMatch | null {
  const next = codePointAt(s, i + 1)
  if (next === '' || WHITESPACE.test(next)) return null
  if (prev !== '' && DIGIT.test(prev)) return null
  if (escapedAt(s, i)) return null
  const double = next === '$'
  let pos = i + 1 + (double ? 1 : 0)
  let end = -1
  while (end < 0) {
    const at = s.indexOf('$', pos)
    if (at < 0) return null
    if (escapedAt(s, at)) {
      pos = at + 1
      continue
    }
    if (double) {
      if (at + 1 >= s.length) return null
      if (s[at + 1] !== '$') {
        pos = at + 1
        continue
      }
      end = at + 1
    } else {
      end = at
    }
  }
  if (WHITESPACE.test(codePointBefore(s, end))) return null
  const after = codePointAt(s, end + 1)
  if (after !== '' && DIGIT.test(after)) return null
  const text = double ? s.slice(i + 2, end - 1) : s.slice(i + 1, end)
  if (!text) return null
  return { end: end + 1, display: double }
}

function bracketMath(s: string, i: number, close: string, display: boolean): MathMatch | null {
  if (escapedAt(s, i)) return null
  const at = s.indexOf(close, i + 2)
  if (at < 0 || s.slice(i + 2, at).trim() === '') return null
  return { end: at + 2, display }
}

export function matchInlineMath(s: string, i: number, prev: string): MathMatch | null {
  const c = s[i]
  if (c === '$') return dollarMath(s, i, prev)
  if (c !== '\\') return null
  const n = s[i + 1]
  if (n === '(') return bracketMath(s, i, '\\)', false)
  if (n === '[') return bracketMath(s, i, '\\]', true)
  return null
}

function indentWidth(lead: string): number {
  let width = 0
  for (const ch of lead) width = ch === '\t' ? width + 4 - (width % 4) : width + 1
  return width
}

function consumedOf(lines: string[], last: number): string {
  return lines.slice(0, last + 1).join('\n') + (last + 1 < lines.length ? '\n' : '')
}

export function matchBlockMath(src: string): BlockMath | null {
  const lines = src.split('\n')
  const first = lines[0] ?? ''
  const lead = /^[ \t]*/.exec(first)?.[0] ?? ''
  if (indentWidth(lead) >= 4 || !first.startsWith('$$', lead.length)) return null
  const head = first.slice(lead.length).trim()
  if (head.length > 3 && head.endsWith('$$')) {
    return { raw: first.trimEnd(), consumed: consumedOf(lines, 0) }
  }
  for (let at = 1; at < lines.length; at += 1) {
    const text = (lines[at] ?? '').trim()
    if (text.endsWith('$$')) {
      const raw = [...lines.slice(0, at), (lines[at] ?? '').trimEnd()].join('\n')
      return { raw, consumed: consumedOf(lines, at) }
    }
    if (text === '') return null
  }
  return null
}

export function matchBracketBlock(src: string): BlockMath | null {
  const lines = src.split('\n')
  const first = lines[0] ?? ''
  const lead = /^[ \t]*/.exec(first)?.[0] ?? ''
  if (indentWidth(lead) >= 4 || !first.startsWith('\\[', lead.length)) return null
  const parts: string[] = []
  const rest = first.slice(lead.length + 2)
  let last = -1
  let tail = ''
  const close = rest.indexOf('\\]')
  if (close >= 0) {
    parts.push(rest.slice(0, close))
    tail = rest.slice(close + 2)
    last = 0
  } else {
    parts.push(rest)
    for (let at = 1; at < lines.length; at += 1) {
      const text = (lines[at] ?? '').trimStart()
      if (text === '') return null
      const closing = text.indexOf('\\]')
      if (closing >= 0) {
        parts.push(text.slice(0, closing))
        tail = text.slice(closing + 2)
        last = at
        break
      }
      parts.push(text)
    }
  }
  if (last < 0 || tail.trim() !== '' || parts.join('\n').trim() === '') return null
  const body = lines.slice(0, last + 1)
  const lastLine = body[last] ?? ''
  const raw = [...body.slice(0, last), lastLine.slice(0, lastLine.length - tail.length)].join('\n')
  return { raw, consumed: consumedOf(lines, last) }
}

export function matchBlock(src: string): BlockMath | null {
  return matchBlockMath(src) ?? matchBracketBlock(src)
}

export function bracketBlockStart(src: string): number {
  let at = src.indexOf('\n')
  while (at >= 0) {
    const rest = src.slice(at + 1)
    if (/^[ \t]*\\\[/.test(rest) && matchBracketBlock(rest)) return at
    at = src.indexOf('\n', at + 1)
  }
  return -1
}

export function codeSpans(text: string): [number, number][] {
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

const LINK_DESTINATION =
  /\]\(\s*(?:<[^<>\n]*>|(?:[^\s()\\]|\\.|\((?:[^\s()\\]|\\.)*\))*)(?:\s+(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\)))?\s*\)/g
const SCHEME_URL =
  /(?<![A-Za-z0-9.+-])(?:https?|ftp):\/\/(?:[^\s<>()[\]{}"']|\([^\s<>)]*\)|\[[^\s<>\]]*\]|\{[^\s<>}]*\})+/gi
const ANGLE_AUTOLINK = /<(?:[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*|[^\s@<>]+@[^\s@<>]+)>/g
const INLINE_HTML =
  /<[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z_:][\w:.-]*(?:\s*=\s*(?:[^\s"'=<>`]+|'[^']*'|"[^"]*"))?)*\s*\/?>|<\/[A-Za-z][A-Za-z0-9-]*\s*>/g

function labelStart(unit: string, close: number): number {
  let depth = 0
  for (let at = close - 1; at >= 0; at -= 1) {
    if (escapedAt(unit, at)) continue
    if (unit[at] === ']') depth += 1
    else if (unit[at] === '[') {
      if (depth === 0) return at
      depth -= 1
    }
  }
  return -1
}

export function opaqueInline(unit: string): [number, number][] {
  const ranges: [number, number][] = []
  for (const found of unit.matchAll(LINK_DESTINATION)) {
    const open = labelStart(unit, found.index)
    if (open < 0) continue
    ranges.push([found.index + 1, found.index + found[0].length])
    if (unit[open - 1] === '!') ranges.push([open, found.index])
  }
  for (const url of unit.matchAll(SCHEME_URL)) {
    const trimmed = url[0].replace(/[.,;:!?*_~-]+$/, '')
    ranges.push([url.index, url.index + trimmed.length])
  }
  for (const link of unit.matchAll(ANGLE_AUTOLINK)) {
    ranges.push([link.index, link.index + link[0].length])
  }
  for (const tag of unit.matchAll(INLINE_HTML)) {
    ranges.push([tag.index, tag.index + tag[0].length])
  }
  return ranges
}

export function mathSpans(
  unit: string,
  skip: readonly (readonly [number, number])[] = [],
): MathSpan[] {
  const prefix = UNIT_PREFIX.exec(unit)?.[0].length ?? 0
  const spans: MathSpan[] = []
  const ranges = [...skip].sort((a, b) => a[0] - b[0])
  let range = 0
  let i = 0
  while (i < unit.length) {
    while (
      range < ranges.length &&
      ((ranges[range]?.[1] ?? 0) <= i || (ranges[range]?.[0] ?? 0) < i)
    )
      range += 1
    const current = ranges[range]
    if (current && current[0] === i) {
      i = current[1]
      continue
    }
    const c = unit[i]
    if (c === '$' || c === '\\') {
      const prev = i > prefix ? codePointBefore(unit, i) : ''
      const match = matchInlineMath(unit, i, prev)
      if (match) {
        spans.push({ from: i, to: match.end, display: match.display })
        i = match.end
        continue
      }
    }
    i += 1
  }
  return spans
}

export function inlineMathSpans(unit: string): MathSpan[] {
  const code = codeSpans(unit)
  return mathSpans(unit, [...code, ...opaqueInline(unit)])
}

export function maskMath(
  unit: string,
  token: (raw: string) => string,
  skipSpan: (span: MathSpan, raw: string) => boolean = () => false,
): string | null {
  if (!unit.includes('$') && !unit.includes('\\')) return null
  const spans = inlineMathSpans(unit).filter(
    (span) => !skipSpan(span, unit.slice(span.from, span.to)),
  )
  if (spans.length === 0) return null
  let text = ''
  let last = 0
  for (const span of spans) {
    text += unit.slice(last, span.from) + token(unit.slice(span.from, span.to))
    last = span.to
  }
  return text + unit.slice(last)
}

const NONCE_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'

export function pickNonce(source: string, length = 12): string {
  const random = () => {
    let nonce = ''
    for (let at = 0; at < length; at += 1)
      nonce +=
        NONCE_ALPHABET[Math.floor(Math.random() * NONCE_ALPHABET.length) % NONCE_ALPHABET.length]
    return nonce
  }
  let nonce = random()
  for (let attempt = 0; attempt < 8 && source.includes(nonce); attempt += 1) nonce = random()
  const base = nonce
  for (let counter = 0; source.includes(nonce); counter += 1)
    nonce = `${base}${counter.toString(36)}`
  return nonce
}

function kindProblem(raw: string, block: boolean): string | null {
  const whole = matchBlock(raw)
  if (block) {
    if (whole && whole.raw === raw) return null
    return 'Write a display formula between $$ ... $$ or \\[ ... \\].'
  }
  const inline = matchInlineMath(raw, 0, '')
  if (inline && inline.end === raw.length && !inline.display) return null
  return 'This is not a formula that fits inside a sentence. Write it between $ ... $ or \\( ... \\).'
}

export function hasTexComment(raw: string): boolean {
  return /(^|[^\\])(\\\\)*%/.test(raw)
}

export function formulaProblem(
  raw: string,
  insideTable: boolean,
  block: boolean,
  insideOrdered = false,
): string | null {
  if (!raw.trim()) return 'Write the formula first.'
  if (raw.length > MAX_FORMULA_CHARS) return `Keep a formula under ${MAX_FORMULA_CHARS} characters.`
  if (/\n[ \t]*\n/.test(raw)) return 'A formula cannot contain an empty line.'
  if (insideOrdered && block && raw.includes('\n') && hasTexComment(raw))
    return 'A formula with a % comment cannot span several lines in a list that has numbered items. Write it on one line or remove the comment.'
  if (insideTable && raw.includes('|'))
    return 'A table cell cannot hold a bar. Write \\mid or \\vert instead.'
  if (kindProblem(raw, block))
    return 'The formula has a stray dollar sign. Write \\$ for a dollar sign inside it.'
  return null
}

export function delimited(tex: string, display: boolean): string {
  return display ? `$$${tex}$$` : `$${tex}$`
}

export function texOf(raw: string): { tex: string; display: boolean } {
  const trimmed = raw.trim()
  if (trimmed.startsWith('$$') && trimmed.endsWith('$$') && trimmed.length >= 4)
    return { tex: trimmed.slice(2, -2).trim(), display: true }
  if (trimmed.startsWith('\\[') && trimmed.endsWith('\\]') && trimmed.length >= 4)
    return { tex: trimmed.slice(2, -2).trim(), display: true }
  if (trimmed.startsWith('\\(') && trimmed.endsWith('\\)') && trimmed.length >= 4)
    return { tex: trimmed.slice(2, -2).trim(), display: false }
  if (trimmed.startsWith('$') && trimmed.endsWith('$') && trimmed.length >= 2)
    return { tex: trimmed.slice(1, -1).trim(), display: false }
  return { tex: trimmed, display: false }
}

export function normalizeFormula(input: string, block: boolean): string {
  const trimmed = input.trim()
  if (!trimmed) return ''
  if (!kindProblem(trimmed, block)) return trimmed
  return delimited(texOf(trimmed).tex, block)
}
