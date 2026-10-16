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

export function headingLabel(raw: string): string {
  return raw
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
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
  source.split('\n').forEach((line, index) => {
    if (fence) {
      const closing = CLOSING_FENCE.exec(line)?.[1]
      if (closing && closing[0] === fence[0] && closing.length >= fence.length) fence = null
      return
    }
    const opening = FENCE.exec(line)?.[1]
    if (opening) {
      fence = opening
      return
    }
    const heading = ATX_HEADING.exec(line)
    if (!heading) return
    const raw = heading[2] ?? ''
    headings.push({
      level: (heading[1] ?? '').length,
      line: index + 1,
      id: next(raw, headings.length === 0 ? firstId : undefined),
      text: headingLabel(raw),
    })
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
