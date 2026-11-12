export const MAX_NESTING = 32
const MAX_INLINE_MARKERS = 4096

const CONTAINER_MARKER =
  / {0,3}(?:(>)[ \t]?|\[\^[^\]\s]{1,999}\]:[ \t]*|(?:[-+*]|\d{1,9}[.)])(?:[ \t]+|$))/y
const LINE_ENDING = /(\r\n|\r|\n)/
const INLINE_MARKER = /[*~[]|(?<![\p{L}\p{N}])_|_(?![\p{L}\p{N}])/gu
const BLANK_LINE = /^(?:[ \t]*>)*[ \t]*$/
const INLINE_BLOCK_START = /^ {0,3}(?:(?:[-+*]|1[.)])[ \t]+\S|#{1,6}(?:[ \t]|$))/

const LITERAL_INLINE = {
  disable: {
    null: [
      'attention',
      'strikethrough',
      'labelStartLink',
      'labelStartImage',
      'labelEnd',
      'gfmFootnoteCall',
      'gfmPotentialFootnoteCall',
    ],
  },
}

function thematicBreakStarts(line: string): { from: number; to: number } {
  let index = line.length - 1
  while (index >= 0 && (line[index] === ' ' || line[index] === '\t')) index--
  const mark = line[index]
  if (mark !== '-' && mark !== '*' && mark !== '_') return { from: 1, to: 0 }
  let marks = 0
  let to = -1
  for (; index >= 0; index--) {
    const char = line[index]
    if (char === mark) {
      marks++
      if (marks === 3) to = index
    } else if (char !== ' ' && char !== '\t') break
  }
  return { from: index + 1, to }
}

function boundLine(line: string): string {
  const thematic = thematicBreakStarts(line)
  let kept = ''
  let depth = 0
  let pos = 0
  for (;;) {
    CONTAINER_MARKER.lastIndex = pos
    const marker = CONTAINER_MARKER.exec(line)
    if (!marker) break
    if (marker[1] === undefined && pos >= thematic.from && pos <= thematic.to) break
    if (depth < MAX_NESTING) kept += marker[0]
    depth++
    pos = CONTAINER_MARKER.lastIndex
  }
  return depth > MAX_NESTING ? kept + line.slice(pos) : line
}

function countInlineMarkers(line: string, budget: number): number {
  INLINE_MARKER.lastIndex = 0
  let count = 0
  while (count <= budget && INLINE_MARKER.exec(line)) count++
  return count
}

export function limitMarkdown(source: string): { source: string; literalInline: boolean } {
  const parts = source.split(LINE_ENDING)
  let markers = 0
  let literalInline = false
  for (let index = 0; index < parts.length; index += 2) {
    const line = parts[index] ?? ''
    parts[index] = boundLine(line)
    if (literalInline) continue
    if (BLANK_LINE.test(line) || INLINE_BLOCK_START.test(line)) markers = 0
    markers += countInlineMarkers(line, MAX_INLINE_MARKERS - markers)
    literalInline = markers > MAX_INLINE_MARKERS
  }
  return { source: parts.join(''), literalInline }
}

interface Token {
  type: string
  _spread?: boolean
}

interface MdastNode {
  type: string
  children: MdastNode[]
  [field: string]: unknown
}

interface CompileContext {
  stack: MdastNode[]
  enter(node: MdastNode, token: Token): void
  exit(token: Token): void
  data: { expectingFirstListItemValue?: boolean }
}

interface UnifiedData {
  fromMarkdownExtensions?: unknown[]
  micromarkExtensions?: unknown[]
}

type Kind = 'block' | 'inline'

function nestingLimiter() {
  const depth: Record<Kind, number> = { block: 0, inline: 0 }
  const open: boolean[] = []
  const items: boolean[] = []

  function enter(
    kind: Kind | null,
    create: (token: Token) => MdastNode,
    after?: (this: CompileContext) => void,
  ) {
    return function (this: CompileContext, token: Token) {
      const current = kind ? depth[kind] : depth.block
      const keep = current < MAX_NESTING
      open.push(keep)
      if (token.type === 'listItem') items.push(keep)
      if (kind) depth[kind]++
      if (!keep) return
      this.enter(create(token), token)
      after?.call(this)
    }
  }

  function exit(kind: Kind | null) {
    return function (this: CompileContext, token: Token) {
      if (kind) depth[kind]--
      if (token.type === 'listItem') items.pop()
      if (open.pop()) this.exit(token)
    }
  }

  const list = (token: Token): MdastNode => ({
    type: 'list',
    ordered: token.type === 'listOrdered',
    start: null,
    spread: token._spread,
    children: [],
  })
  const expectStart = function (this: CompileContext) {
    this.data.expectingFirstListItemValue = true
  }
  const check = function (this: CompileContext, token: Token) {
    const item = this.stack[this.stack.length - 2]
    if (!items.at(-1) || item?.type !== 'listItem') return
    item.checked = token.type === 'taskListCheckValueChecked'
  }

  return {
    enter: {
      blockQuote: enter('block', () => ({ type: 'blockquote', children: [] })),
      listOrdered: enter(null, list, expectStart),
      listUnordered: enter(null, list),
      listItem: enter('block', (token) => ({
        type: 'listItem',
        spread: token._spread,
        checked: null,
        children: [],
      })),
      emphasis: enter('inline', () => ({ type: 'emphasis', children: [] })),
      strong: enter('inline', () => ({ type: 'strong', children: [] })),
      strikethrough: enter('inline', () => ({ type: 'delete', children: [] })),
    },
    exit: {
      blockQuote: exit('block'),
      listOrdered: exit(null),
      listUnordered: exit(null),
      listItem: exit('block'),
      emphasis: exit('inline'),
      strong: exit('inline'),
      strikethrough: exit('inline'),
      taskListCheckValueChecked: check,
      taskListCheckValueUnchecked: check,
    },
  }
}

export function remarkBoundNesting(this: { data(): object }) {
  const data = this.data() as UnifiedData
  data.fromMarkdownExtensions = [...(data.fromMarkdownExtensions ?? []), nestingLimiter()]
}

export function remarkLiteralInline(this: { data(): object }) {
  const data = this.data() as UnifiedData
  data.micromarkExtensions = [...(data.micromarkExtensions ?? []), LITERAL_INLINE]
}
