export interface ProseHeading {
  level: number
  line: number
  id: string
  text: string
}

export interface MdNode {
  type: string
  value?: string
  depth?: number
  lang?: string | null
  children?: MdNode[]
  data?: { hName?: string; hProperties?: Record<string, unknown> }
  position?: { start: { line: number } }
}

const ATX_HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/
const SETEXT_UNDERLINE = /^ {0,3}(=+|-+)[ \t]*$/
const QUOTE_PREFIX = /^(?: {0,3}> ?)+/
const INTERRUPTS_PARAGRAPH = /^ {0,3}(?:[-*+][ \t]|1[.)][ \t]|\|)/
const NOT_PARAGRAPH_START = /^(?: {4,}|\t|\s*[-*+][ \t]|\s*\d+[.)][ \t]|\s*\||\s*<)/
const FENCE = /^ {0,3}(`{3,}|~{3,})/
const CLOSING_FENCE = /^ {0,3}(`{3,}|~{3,})[ \t]*$/
const CALLOUT_MARKER = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][ \t]*\n?/i
const WARN_KINDS = new Set(['WARNING', 'CAUTION', 'IMPORTANT'])

export function headingSlug(text: string): string {
  return (
    text
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'section'
  )
}

const INLINE_LINK = /!?\[([^\]]*)\]\([^)]*\)/g

export function headingLabel(raw: string): string {
  return raw
    .replace(INLINE_LINK, '$1')
    .replace(/[`*_~]/g, '')
    .trim()
}

export function uniqueIds(
  reserved: readonly string[] = [],
): (text: string, explicit?: string) => string {
  const taken = new Set<string>(reserved)
  const counters = new Map<string, number>()
  return (text, explicit) => {
    if (explicit) return explicit
    const base = headingSlug(text)
    let id = base
    let count = counters.get(base) ?? 0
    while (taken.has(id)) {
      count += 1
      id = `${base}-${count}`
    }
    counters.set(base, count)
    taken.add(id)
    return id
  }
}

export function outlineOf(
  source: string,
  next: (text: string, explicit?: string) => string = uniqueIds(),
  firstId?: string,
): ProseHeading[] {
  const headings: ProseHeading[] = []
  let fence: string | null = null
  let paragraph: { start: number; lines: string[] } | null = null
  const add = (level: number, line: number, raw: string) => {
    headings.push({
      level,
      line,
      id: next(raw.replace(INLINE_LINK, '$1'), headings.length === 0 ? firstId : undefined),
      text: headingLabel(raw),
    })
  }
  let quoteDepth = 0
  let blockOpen = false
  source
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .forEach((raw, index) => {
      const prefix = QUOTE_PREFIX.exec(raw)?.[0] ?? ''
      const depth = prefix.split('>').length - 1
      const line = raw.slice(prefix.length)
      if (depth !== quoteDepth) {
        quoteDepth = depth
        paragraph = null
        blockOpen = false
      }
      if (fence) {
        const closing = CLOSING_FENCE.exec(line)?.[1]
        if (closing && closing[0] === fence[0] && closing.length >= fence.length) fence = null
        return
      }
      const opening = FENCE.exec(line)?.[1]
      if (opening) {
        fence = opening
        paragraph = null
        blockOpen = true
        return
      }
      const underline = SETEXT_UNDERLINE.exec(line)?.[1]
      if (underline && paragraph) {
        add(underline[0] === '=' ? 1 : 2, paragraph.start, paragraph.lines.join(' '))
        paragraph = null
        return
      }
      const heading = ATX_HEADING.exec(line)
      if (heading) {
        paragraph = null
        add((heading[1] ?? '').length, index + 1, heading[2] ?? '')
        return
      }
      if (line.trim() === '') {
        paragraph = null
        blockOpen = false
      } else if (paragraph) {
        if (INTERRUPTS_PARAGRAPH.test(line)) {
          paragraph = null
          blockOpen = true
        } else {
          paragraph.lines.push(line.trim())
        }
      } else if (!blockOpen) {
        if (NOT_PARAGRAPH_START.test(line)) blockOpen = true
        else paragraph = { start: index + 1, lines: [line.trim()] }
      }
    })
  return headings
}

function textOf(node: MdNode): string {
  if (typeof node.value === 'string') return node.value
  return (node.children ?? []).map(textOf).join('')
}

export function visit(node: MdNode, run: (node: MdNode) => void): void {
  run(node)
  for (const child of node.children ?? []) visit(child, run)
}

function markCallout(blockquote: MdNode): void {
  const paragraph = blockquote.children?.[0]
  const first = paragraph?.type === 'paragraph' ? paragraph.children?.[0] : undefined
  if (first?.type !== 'text' || typeof first.value !== 'string') return
  const marker = CALLOUT_MARKER.exec(first.value)
  if (!marker) return
  first.value = first.value.slice(marker[0].length)
  const kind = (marker[1] ?? '').toUpperCase()
  blockquote.data = {
    ...blockquote.data,
    hProperties: { 'data-callout': WARN_KINDS.has(kind) ? 'warn' : 'neutral' },
  }
}

export function proseRemarkPlugin(outline: readonly ProseHeading[]) {
  const byLine = new Map(outline.map((heading) => [heading.line, heading.id]))
  return () => (tree: MdNode) => {
    const taken = new Set(byLine.values())
    const fallback = uniqueIds()
    visit(tree, (node) => {
      if (node.type === 'blockquote') markCallout(node)
      if (node.type !== 'heading') return
      let id = byLine.get(node.position?.start.line ?? -1)
      if (id === undefined) {
        do id = fallback(textOf(node))
        while (taken.has(id))
        taken.add(id)
      }
      node.data = { ...node.data, hProperties: { ...node.data?.hProperties, id } }
    })
  }
}

export function focusableTablesRemarkPlugin() {
  return (tree: MdNode) => {
    visit(tree, (node) => {
      if (node.type !== 'table') return
      node.data = { ...node.data, hProperties: { ...node.data?.hProperties, tabIndex: 0 } }
    })
  }
}

function startsSection(node: MdNode): boolean {
  return node.type === 'heading' && (node.depth ?? 0) <= 2
}

export function sectionsRemarkPlugin() {
  return () => (tree: MdNode) => {
    const sections: MdNode[] = []
    for (const child of tree.children ?? []) {
      const current = sections[sections.length - 1]
      if (current === undefined || startsSection(child)) {
        sections.push({ type: 'proseSection', data: { hName: 'section' }, children: [child] })
      } else {
        current.children?.push(child)
      }
    }
    tree.children = sections
  }
}
