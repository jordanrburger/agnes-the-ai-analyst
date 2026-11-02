import type { JSONContent } from '@tiptap/core'
import { mathSpans } from './math'

const STRAY_DOLLAR = ''
const OPEN = ''
const CLOSE = ''
const NOT_TEXT = '￼'
const MARKDOWN_ESCAPED = /[\\`*_[\]~]/
const SLOT = new RegExp(`${OPEN}(\\d+)${CLOSE}`, 'g')
const LIST_MARKER = /(?:[-*+]|\d+[.)])[ \t]/
const CONTAINER_PREFIX = /^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)*/

function isCode(node: JSONContent): boolean {
  return (node.marks ?? []).some((mark) => mark.type === 'code')
}

function escapeStray(node: JSONContent): JSONContent {
  const children = node.content
  if (!children || node.type === 'codeBlock') return node
  if (!children.some((child) => child.type === 'text' || child.type === 'mathInline'))
    return { ...node, content: children.map(escapeStray) }
  let flat = ''
  const owners: [number, number][] = []
  children.forEach((child, index) => {
    if (child.type !== 'text') {
      flat += child.type === 'hardBreak' ? '\n' : NOT_TEXT
      owners.push([index, 0])
      return
    }
    const text = child.text ?? ''
    for (let at = 0; at < text.length; at += 1) {
      const c = text[at] ?? ''
      if (isCode(child)) {
        flat += NOT_TEXT
        owners.push([index, at])
        continue
      }
      if (MARKDOWN_ESCAPED.test(c)) {
        flat += '\\'
        owners.push([index, at])
      }
      flat += c
      owners.push([index, at])
    }
  })
  const marked = new Set<string>()
  const mark = (flatIndex: number) => {
    const owner = owners[flatIndex]
    if (owner) marked.add(`${owner[0]}:${owner[1]}`)
  }
  for (const span of mathSpans(flat)) {
    if (flat[span.from] !== '$') continue
    const width = span.display ? 2 : 1
    for (let k = 0; k < width; k += 1) {
      mark(span.from + k)
      mark(span.to - 1 - k)
    }
  }
  if (marked.size === 0) return node
  return {
    ...node,
    content: children.map((child, index) => {
      if (child.type !== 'text' || isCode(child)) return child
      const text = child.text ?? ''
      let changed = ''
      for (let at = 0; at < text.length; at += 1)
        changed += text[at] === '$' && marked.has(`${index}:${at}`) ? STRAY_DOLLAR : text[at]
      return { ...child, text: changed }
    }),
  }
}

function slotted(node: JSONContent, raws: string[]): JSONContent {
  if (node.type === 'mathInline') {
    raws.push(String(node.attrs?.raw ?? ''))
    return { type: 'text', text: `${OPEN}${raws.length - 1}${CLOSE}`, marks: node.marks }
  }
  if (node.type === 'mathBlock') {
    raws.push(String(node.attrs?.raw ?? ''))
    return {
      type: 'paragraph',
      content: [{ type: 'text', text: `${OPEN}${raws.length - 1}${CLOSE}` }],
    }
  }
  if (!node.content) return node
  return { ...node, content: node.content.map((child) => slotted(child, raws)) }
}

export interface PreparedMath {
  content: JSONContent
  restore: (markdown: string) => string
}

export function prepareMath(content: JSONContent, escapeStrayDollars: boolean): PreparedMath {
  const raws: string[] = []
  const escaped = escapeStrayDollars ? escapeStray(content) : content
  const prepared = slotted(escaped, raws)
  return {
    content: prepared,
    restore: (markdown) =>
      markdown
        .replace(SLOT, (_match, index: string, offset: number, whole: string) => {
          const raw = raws[Number(index)] ?? ''
          if (!raw.includes('\n')) return raw
          const lineStart = whole.lastIndexOf('\n', offset - 1) + 1
          const line = whole.slice(lineStart)
          const container = CONTAINER_PREFIX.exec(line)?.[0] ?? ''
          const prefix = container.replace(/[^\s>]/g, ' ')
          const lines = raw.split('\n')
          const inList = LIST_MARKER.test(container)
          return lines
            .map((text, index) => (index > 0 && inList ? text.trimStart() : text))
            .join(`\n${prefix}`)
        })
        .split(STRAY_DOLLAR)
        .join('\\$'),
  }
}

export function hasFormula(text: string, raw: string): boolean {
  const lines = text.split('\n')
  const want = raw.split('\n')
  if (want.length === 1) return text.includes(raw)
  const blank = /^[ \t>]*$/
  const last = want.length - 1
  for (let at = 0; at + last < lines.length; at += 1) {
    if (!(lines[at] ?? '').endsWith(want[0] ?? '')) continue
    let ok = true
    for (let k = 1; k < last && ok; k += 1) {
      const line = lines[at + k] ?? ''
      const piece = want[k] ?? ''
      ok = line.endsWith(piece) && blank.test(line.slice(0, line.length - piece.length))
    }
    if (!ok) continue
    const tail = lines[at + last] ?? ''
    const piece = want[last] ?? ''
    for (let m = 0; m <= tail.length; m += 1) {
      if (!blank.test(tail.slice(0, m))) break
      if (tail.startsWith(piece, m)) return true
    }
  }
  return false
}
