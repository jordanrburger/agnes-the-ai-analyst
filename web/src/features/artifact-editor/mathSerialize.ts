import type { JSONContent } from '@tiptap/core'
import { hasTexComment, mathSpans, opaqueInline, pickNonce } from './math'

export const LIST_TYPES = new Set(['orderedList', 'bulletList', 'taskList'])
const OPEN = '\uE010'
const CLOSE = '\uE011'
const NOT_TEXT = '\uFFFC'
const MARKDOWN_ESCAPED = /[\\`*_[\]~]/
const CONTAINER_PREFIX = /^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?)*/
function isCode(node: JSONContent): boolean {
  return (node.marks ?? []).some((mark) => mark.type === 'code')
}

export function containsOrdered(node: JSONContent): boolean {
  if (node.type === 'orderedList') return true
  return (node.content ?? []).some(containsOrdered)
}

function escapeStray(node: JSONContent, stray: string, ordered = false): JSONContent {
  const children = node.content
  if (!children || node.type === 'codeBlock') return node
  if (!children.some((child) => child.type === 'text' || child.type === 'mathInline')) {
    const inOrdered = ordered || (LIST_TYPES.has(String(node.type)) && containsOrdered(node))
    return { ...node, content: children.map((child) => escapeStray(child, stray, inOrdered)) }
  }
  let flat = ''
  const owners: [number, number][] = []
  const opaque: [number, number][] = []
  children.forEach((child, index) => {
    const segmentStart = flat.length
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
    if (!isCode(child)) {
      for (const [from, to] of opaqueInline(flat.slice(segmentStart)))
        opaque.push([segmentStart + from, segmentStart + to])
    }
  })
  const marked = new Set<string>()
  const mark = (flatIndex: number) => {
    const owner = owners[flatIndex]
    if (owner) marked.add(`${owner[0]}:${owner[1]}`)
  }
  for (const span of mathSpans(flat, opaque)) {
    if (flat[span.from] !== '$') continue
    if (ordered && span.display && flat.slice(span.from, span.to).includes('\n')) continue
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
        changed += text[at] === '$' && marked.has(`${index}:${at}`) ? stray : text[at]
      return { ...child, text: changed }
    }),
  }
}

export function collapseDisplay(raw: string): string {
  return raw
    .split('\n')
    .map((line) => line.trim())
    .join(' ')
}

export function canCollapse(raw: string): boolean {
  return raw.includes('\n') && !hasTexComment(raw)
}

function slotted(
  node: JSONContent,
  raws: string[],
  slot: (index: number) => string,
  ordered = false,
): JSONContent {
  if (node.type === 'mathInline') {
    raws.push(String(node.attrs?.raw ?? ''))
    return { type: 'text', text: slot(raws.length - 1), marks: node.marks }
  }
  if (node.type === 'mathBlock') {
    const raw = String(node.attrs?.raw ?? '')
    raws.push(ordered && canCollapse(raw) ? collapseDisplay(raw) : raw)
    return { type: 'paragraph', content: [{ type: 'text', text: slot(raws.length - 1) }] }
  }
  if (!node.content) return node
  const inOrdered = ordered || (LIST_TYPES.has(String(node.type)) && containsOrdered(node))
  return { ...node, content: node.content.map((child) => slotted(child, raws, slot, inOrdered)) }
}

export interface PreparedMath {
  content: JSONContent
  restore: (markdown: string) => string
}

export function prepareMath(content: JSONContent, escapeStrayDollars: boolean): PreparedMath {
  const source = JSON.stringify(content)
  const nonce = pickNonce(source)
  const slot = (index: number) => `${OPEN}${nonce}${index}${CLOSE}`
  const stray = `${OPEN}${nonce}s${CLOSE}`
  const pattern = new RegExp(`${OPEN}${nonce}(\\d+|s)${CLOSE}`, 'g')
  const raws: string[] = []
  const escaped = escapeStrayDollars ? escapeStray(content, stray) : content
  const prepared = slotted(escaped, raws, slot)
  return {
    content: prepared,
    restore: (markdown) =>
      markdown.replace(pattern, (_match, index: string, offset: number, whole: string) => {
        if (index === 's') return '\\$'
        const raw = raws[Number(index)] ?? ''
        if (!raw.includes('\n')) return raw
        const lineStart = whole.lastIndexOf('\n', offset - 1) + 1
        const line = whole.slice(lineStart)
        const prefix = (CONTAINER_PREFIX.exec(line)?.[0] ?? '').replace(/[^\s>]/g, ' ')
        return raw.split('\n').join(`\n${prefix}`)
      }),
  }
}

export function formulaPrefixes(text: string, raw: string): Set<string> {
  const found = new Set<string>()
  const lines = text.split('\n')
  const want = raw.split('\n')
  if (want.length === 1) {
    if (text.includes(raw)) found.add('')
    return found
  }
  const blank = /^[ \t>]*$/
  const last = want.length - 1
  const fits = (at: number, prefix: string) => {
    for (let k = 1; k < last; k += 1) {
      if ((lines[at + k] ?? '') !== prefix + (want[k] ?? '')) return false
    }
    return (lines[at + last] ?? '').startsWith(prefix + (want[last] ?? ''))
  }
  for (let at = 0; at + last < lines.length; at += 1) {
    if (!(lines[at] ?? '').endsWith(want[0] ?? '')) continue
    const second = lines[at + 1] ?? ''
    const piece = want[1] ?? ''
    if (last >= 2) {
      if (!second.endsWith(piece)) continue
      const prefix = second.slice(0, second.length - piece.length)
      if (blank.test(prefix) && fits(at, prefix)) found.add(prefix)
      continue
    }
    for (let m = 0; m <= second.length && blank.test(second.slice(0, m)); m += 1) {
      if (second.startsWith(piece, m)) found.add(second.slice(0, m))
    }
  }
  return found
}
