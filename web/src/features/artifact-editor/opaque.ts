export type OpaqueKind = 'html' | 'mermaid'

const BLOCK_TAGS =
  'address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul'

interface HtmlStart {
  end: RegExp | null
  interrupts: boolean
}

const HTML_STARTS: { test: RegExp; start: HtmlStart }[] = [
  {
    test: /^<(?:script|pre|style|textarea)(?:\s|>|$)/i,
    start: { end: /<\/(?:script|pre|style|textarea)>/i, interrupts: true },
  },
  { test: /^<!--/, start: { end: /-->/, interrupts: true } },
  { test: /^<\?/, start: { end: /\?>/, interrupts: true } },
  { test: /^<!\[CDATA\[/, start: { end: /\]\]>/, interrupts: true } },
  { test: /^<![A-Za-z]/, start: { end: />/, interrupts: true } },
  {
    test: new RegExp(`^</?(?:${BLOCK_TAGS})(?:\\s|/?>|$)`, 'i'),
    start: { end: null, interrupts: true },
  },
  {
    test: /^(?:<[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z_:][\w:.-]*(?:\s*=\s*(?:[^\s"'=<>`]+|'[^']*'|"[^"]*"))?)*\s*\/?>|<\/[A-Za-z][A-Za-z0-9-]*\s*>)\s*$/,
    start: { end: null, interrupts: false },
  },
]

const MERMAID_FENCE = /^(`{3,}|~{3,})[ \t]*mermaid(?:[ \t].*)?$/i
const BLANK = /^[ \t]*$/

function htmlStart(line: string, afterBlank: boolean): HtmlStart | null {
  for (const { test, start } of HTML_STARTS) {
    if (test.test(line) && (start.interrupts || afterBlank)) return start
  }
  return null
}

export interface Consumed {
  kind: OpaqueKind
  lines: number
}

export function consumeAt(
  lines: readonly string[],
  index: number,
  afterBlank: boolean,
): Consumed | null {
  const first = lines[index] ?? ''
  const fence = MERMAID_FENCE.exec(first)
  if (fence) {
    const mark = (fence[1] ?? '`')[0] ?? '`'
    const length = (fence[1] ?? '').length
    const closing = new RegExp(`^${mark === '`' ? '`' : '~'}{${length},}[ \\t]*$`)
    let end = index + 1
    while (end < lines.length && !closing.test(lines[end] ?? '')) end += 1
    return { kind: 'mermaid', lines: Math.min(end + 1, lines.length) - index }
  }
  const start = htmlStart(first, afterBlank)
  if (!start) return null
  let end = index
  if (start.end) {
    while (end < lines.length && !start.end.test(lines[end] ?? '')) end += 1
    return { kind: 'html', lines: Math.min(end + 1, lines.length) - index }
  }
  while (end + 1 < lines.length && !BLANK.test(lines[end + 1] ?? '')) end += 1
  return { kind: 'html', lines: end + 1 - index }
}

export function opaqueRawAt(src: string): { raw: string; kind: OpaqueKind } | null {
  const newline = src.indexOf('\n')
  const firstLine = newline < 0 ? src : src.slice(0, newline)
  if (!firstLine.startsWith('<') && !/^(?:`{3,}|~{3,})/.test(firstLine)) return null
  const lines = src.split('\n')
  const found = consumeAt(lines, 0, true)
  if (!found) return null
  const consumed = lines.slice(0, found.lines)
  const raw = consumed.join('\n') + (found.lines < lines.length ? '\n' : '')
  return { raw, kind: found.kind }
}

export function opaqueStartIndex(src: string): number {
  let offset = 0
  const lines = src.split('\n')
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    if ((line.startsWith('<') || /^(?:`{3,}|~{3,})/.test(line)) && consumeAt(lines, i, false))
      return offset
    offset += line.length + 1
  }
  return -1
}
