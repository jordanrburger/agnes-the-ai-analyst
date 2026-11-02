import { Editor, type AnyExtension, type JSONContent } from '@tiptap/core'
import { collapseBlankRuns, tidyProse, findRefusal, REFUSAL_ROUND_TRIP } from './guard'
import { splitFrontMatter } from './frontMatter'
import { mathSpans } from './math'
import { protectSizeLookalikes, restoreSizeLookalikes } from './resizableImage'

export interface Prepared {
  frontMatter: string
  body: string
  refusal: string | null
}

export function prepare(markdown: string): Prepared {
  const { frontMatter, body } = splitFrontMatter(markdown.replace(/\r\n/g, '\n'))
  return { frontMatter, body, refusal: findRefusal(body) }
}

const EMPTY_PARAGRAPH_PARENTS = new Set(['doc', 'blockquote'])

function isEmptyParagraph(node: JSONContent): boolean {
  return node.type === 'paragraph' && !node.content?.length
}

function withoutEmptyParagraphs(node: JSONContent, everywhere = false): JSONContent {
  if (!node.content) return node
  const strip = everywhere || EMPTY_PARAGRAPH_PARENTS.has(String(node.type))
  return {
    ...node,
    content: node.content
      .filter((child) => !(strip && isEmptyParagraph(child)))
      .map((child) => withoutEmptyParagraphs(child, everywhere)),
  }
}

function sameMarks(a: JSONContent, b: JSONContent): boolean {
  return JSON.stringify(a.marks ?? []) === JSON.stringify(b.marks ?? [])
}

function isCode(node: JSONContent): boolean {
  return node.type === 'text' && (node.marks ?? []).some((mark) => mark.type === 'code')
}

function withTidyText(node: JSONContent): JSONContent {
  if (!node.content || node.type === 'codeBlock') return node
  const merged: JSONContent[] = []
  for (const child of node.content.map(withTidyText)) {
    if (child.type !== 'text') {
      merged.push(child)
      continue
    }
    if (isCode(child)) {
      merged.push(child)
      continue
    }
    const text = (child.text ?? '').replace(/\s+/g, ' ')
    const last = merged[merged.length - 1]
    if (last && last.type === 'text' && sameMarks(last, child) && !isCode(last))
      last.text = `${last.text ?? ''}${text}`
    else merged.push({ ...child, text })
  }
  const first = merged[0]
  if (first?.type === 'text' && !isCode(first)) first.text = (first.text ?? '').replace(/^ /, '')
  const last = merged[merged.length - 1]
  if (last?.type === 'text' && !isCode(last)) last.text = (last.text ?? '').replace(/ $/, '')
  return { ...node, content: merged.filter((child) => child.type !== 'text' || child.text) }
}

const TEXT_BLOCKS = new Set(['paragraph', 'heading'])

function withPlainImages(node: JSONContent): JSONContent {
  if (node.type === 'image') {
    const attrs = node.attrs ?? {}
    return {
      ...node,
      attrs: {
        ...attrs,
        alt: attrs.alt ?? '',
        title: attrs.title ?? '',
        width: attrs.width ?? null,
      },
    }
  }
  if (!node.content) return node
  const wrap = !TEXT_BLOCKS.has(String(node.type)) && node.type !== 'codeBlock'
  return {
    ...node,
    content: node.content.map((child) => {
      const plain = withPlainImages(child)
      return wrap && plain.type === 'image' ? { type: 'paragraph', content: [plain] } : plain
    }),
  }
}

function meaningKey(editor: Editor): string {
  return JSON.stringify(
    withTidyText(withPlainImages(withoutEmptyParagraphs(editor.getJSON(), true))),
  )
}

export function contentKey(editor: Editor): string {
  return meaningKey(editor)
}

const STRAY_DOLLAR = '\uE002'
const NOT_TEXT = '\uFFFC'

function escapeStrayDollars(node: JSONContent): JSONContent {
  const children = node.content
  if (!children) return node
  if (!children.some((child) => child.type === 'text' || child.type === 'mathInline'))
    return { ...node, content: children.map(escapeStrayDollars) }
  let flat = ''
  for (const child of children) {
    if (child.type === 'text')
      flat += isCode(child) ? NOT_TEXT.repeat((child.text ?? '').length) : (child.text ?? '')
    else flat += child.type === 'hardBreak' ? '\n' : NOT_TEXT
  }
  const marked = new Set<number>()
  for (const span of mathSpans(flat)) {
    if (flat[span.from] !== '$') continue
    const width = span.display ? 2 : 1
    for (let k = 0; k < width; k += 1) {
      marked.add(span.from + k)
      marked.add(span.to - 1 - k)
    }
  }
  if (marked.size === 0) return node
  let offset = 0
  return {
    ...node,
    content: children.map((child) => {
      if (child.type !== 'text') {
        offset += 1
        return child
      }
      const text = child.text ?? ''
      const start = offset
      offset += text.length
      if (isCode(child)) return child
      let changed = ''
      for (let k = 0; k < text.length; k += 1)
        changed += marked.has(start + k) && text[k] === '$' ? STRAY_DOLLAR : text[k]
      return { ...child, text: changed }
    }),
  }
}

export function serializeContent(editor: Editor, content: JSONContent, escapeStray = true): string {
  const manager = editor.markdown
  if (!manager) throw new Error('The Markdown extension is not loaded')
  const prepared = withoutEmptyParagraphs(content)
  const markdown = restoreSizeLookalikes(
    manager.serialize(protectSizeLookalikes(escapeStray ? escapeStrayDollars(prepared) : prepared)),
  )
    .split(STRAY_DOLLAR)
    .join('\\$')
  const trimmed = tidyProse(collapseBlankRuns(markdown.replace(/^\n+/, '').replace(/\s+$/, '')))
  return trimmed ? `${trimmed}\n` : ''
}

export function serializeBody(editor: Editor): string {
  return serializeContent(editor, editor.getJSON())
}

export function composeMarkdown(frontMatter: string, editor: Editor): string {
  return frontMatter + serializeBody(editor)
}

function opaqueRaws(node: JSONContent, found: string[] = []): string[] {
  if (node.type === 'opaqueBlock') found.push(String(node.attrs?.raw ?? ''))
  for (const child of node.content ?? []) opaqueRaws(child, found)
  return found
}

function mathRaws(node: JSONContent, found: string[] = []): string[] {
  if (node.type === 'mathInline' || node.type === 'mathBlock')
    found.push(String(node.attrs?.raw ?? ''))
  for (const child of node.content ?? []) mathRaws(child, found)
  return found
}

function unprefixed(text: string): string {
  return text
    .split('\n')
    .map((line) => line.replace(/^[ \t>]+/, ''))
    .join('\n')
}

export function writesBackSame(
  editor: Editor,
  markdownBody: string,
  extensions: () => AnyExtension[],
): boolean {
  const scratch = new Editor({
    extensions: extensions(),
    content: markdownBody,
    contentType: 'markdown',
  })
  try {
    return meaningKey(editor) === meaningKey(scratch)
  } finally {
    scratch.destroy()
  }
}

export function verifyRoundTrip(
  editor: Editor,
  body: string,
  extensions: () => AnyExtension[],
): string | null {
  const json = editor.getJSON()
  if (opaqueRaws(json).some((raw) => !body.includes(raw))) return REFUSAL_ROUND_TRIP
  const formulas = mathRaws(json)
  const source = unprefixed(body)
  if (formulas.some((raw) => !source.includes(unprefixed(raw)))) return REFUSAL_ROUND_TRIP
  const written = serializeBody(editor)
  const writtenSource = unprefixed(written)
  if (formulas.some((raw) => !writtenSource.includes(unprefixed(raw)))) return REFUSAL_ROUND_TRIP
  return writesBackSame(editor, written, extensions) ? null : REFUSAL_ROUND_TRIP
}
