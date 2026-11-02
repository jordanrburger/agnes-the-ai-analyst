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
const DIGIT = /[\p{Nd}²³¹]/u
const UNIT_PREFIX = /^(?:[ \t]*(?:>[ \t]?)*)(?:#{1,6}[ \t]+|(?:[-*+]|\d+[.)])[ \t]+)?/

function escapedAt(s: string, pos: number): boolean {
  let backslashes = 0
  for (let at = pos - 1; at >= 0 && s[at] === '\\'; at -= 1) backslashes += 1
  return backslashes % 2 === 1
}

function dollarMath(s: string, i: number, prev: string): MathMatch | null {
  const next = s[i + 1]
  if (next === undefined || WHITESPACE.test(next)) return null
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
  const before = s[end - 1]
  if (before === undefined || WHITESPACE.test(before)) return null
  const after = s[end + 1]
  if (after !== undefined && DIGIT.test(after)) return null
  const text = double ? s.slice(i + 2, end - 1) : s.slice(i + 1, end)
  if (!text) return null
  return { end: end + 1, display: double }
}

function parenMath(s: string, i: number, close: string, display: boolean): MathMatch | null {
  if (escapedAt(s, i)) return null
  const at = s.indexOf(close, i + 2)
  if (at < 0 || at === i + 2) return null
  return { end: at + 2, display }
}

export function matchInlineMath(s: string, i: number, prev: string): MathMatch | null {
  const c = s[i]
  if (c === '$') return dollarMath(s, i, prev)
  if (c !== '\\') return null
  const n = s[i + 1]
  if (n === '(') return parenMath(s, i, '\\)', false)
  if (n === '[') return parenMath(s, i, '\\]', true)
  return null
}

function indentWidth(lead: string): number {
  let width = 0
  for (const ch of lead) width = ch === '\t' ? width + 4 - (width % 4) : width + 1
  return width
}

export function matchBlockMath(src: string): BlockMath | null {
  const lines = src.split('\n')
  const first = lines[0] ?? ''
  const lead = /^[ \t]*/.exec(first)?.[0] ?? ''
  if (indentWidth(lead) >= 4 || !first.startsWith('$$', lead.length)) return null
  const head = first.slice(lead.length).trim()
  let closing = -1
  let last = head
  if (head.length > 3 && head.endsWith('$$')) {
    closing = 0
  } else {
    for (let at = 1; at < lines.length; at += 1) {
      const text = (lines[at] ?? '').trim()
      if (text.endsWith('$$')) {
        closing = at
        last = text
        break
      }
      if (text === '') return null
    }
  }
  if (closing < 0) return null
  const body = lines.slice(1, closing)
  const raw = closing === 0 ? head : [first.slice(lead.length), ...body, last].join('\n')
  const consumed = lines.slice(0, closing + 1).join('\n') + (closing + 1 < lines.length ? '\n' : '')
  return { raw, consumed }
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
    while (range < ranges.length && (ranges[range]?.[1] ?? 0) <= i) range += 1
    const current = ranges[range]
    if (current && current[0] === i) {
      i = current[1]
      continue
    }
    const c = unit[i]
    if (c === '$' || c === '\\') {
      const prev = i > prefix ? (unit[i - 1] ?? '') : unit.slice(-1)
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

export function formulaProblem(raw: string, insideTable: boolean): string | null {
  if (!raw.trim()) return 'Write the formula first.'
  if (raw.length > MAX_FORMULA_CHARS) return `Keep a formula under ${MAX_FORMULA_CHARS} characters.`
  if (/\n[ \t]*\n/.test(raw)) return 'A formula cannot contain an empty line.'
  if (insideTable && raw.includes('|'))
    return 'A table cell cannot hold a bar. Write \\mid or \\vert instead.'
  const inline = matchInlineMath(raw, 0, '')
  if ((!inline || inline.end !== raw.length) && matchBlockMath(raw)?.raw !== raw)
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
  const inline = matchInlineMath(trimmed, 0, '')
  if (inline && inline.end === trimmed.length) return trimmed
  if (matchBlockMath(trimmed)?.raw === trimmed) return trimmed
  return delimited(trimmed, block)
}
