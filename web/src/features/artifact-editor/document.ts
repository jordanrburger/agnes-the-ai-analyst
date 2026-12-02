import { withoutPending } from './pendingUpload'
import { Editor, type AnyExtension, type JSONContent } from '@tiptap/core'
import { collapseBlankRuns, tidyProse, findRefusal, REFUSAL_ROUND_TRIP } from './guard'
import { splitFrontMatter } from './frontMatter'
import {
  LIST_TYPES,
  canCollapse,
  collapseDisplay,
  containsOrdered,
  formulaPrefixes,
  prepareMath,
} from './mathSerialize'
import { protectEmbedLookalikes } from './embedLink'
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

function dedentContinuation(raw: string): string {
  const lines = raw.split('\n')
  const indents = lines
    .slice(1)
    .filter((line) => line.trim() !== '')
    .map((line) => line.length - line.trimStart().length)
  const common = indents.length ? Math.min(...indents) : 0
  return [
    lines[0] ?? '',
    ...lines
      .slice(1)
      .map((line) => line.slice(Math.min(common, line.length - line.trimStart().length))),
  ].join('\n')
}

function withCanonicalMath(node: JSONContent, ordered = false): JSONContent {
  if (node.type === 'mathInline') {
    return {
      ...node,
      attrs: { ...node.attrs, raw: dedentContinuation(String(node.attrs?.raw ?? '')) },
    }
  }
  if (node.type === 'mathBlock') {
    const raw = String(node.attrs?.raw ?? '')
    return {
      ...node,
      attrs: { ...node.attrs, raw: ordered && canCollapse(raw) ? collapseDisplay(raw) : raw },
    }
  }
  if (!node.content) return node
  const inOrdered = ordered || (LIST_TYPES.has(String(node.type)) && containsOrdered(node))
  return { ...node, content: node.content.map((child) => withCanonicalMath(child, inOrdered)) }
}

function meaningOf(content: JSONContent, tolerant: boolean): string {
  const base = withTidyText(withPlainImages(withoutEmptyParagraphs(withoutPending(content), true)))
  return JSON.stringify(tolerant ? withCanonicalMath(base) : base)
}

function meaningKey(editor: Editor, tolerant: boolean): string {
  return meaningOf(editor.getJSON(), tolerant)
}

export function contentKey(editor: Editor): string {
  return meaningKey(editor, false)
}

export function serializeContent(editor: Editor, content: JSONContent, escapeStray = true): string {
  const manager = editor.markdown
  if (!manager) throw new Error('The Markdown extension is not loaded')
  const prepared = prepareMath(withoutEmptyParagraphs(withoutPending(content)), escapeStray)
  const markdown = prepared.restore(
    restoreSizeLookalikes(
      manager.serialize(protectSizeLookalikes(protectEmbedLookalikes(prepared.content))),
    ),
  )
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

export function contentWritesBack(
  content: JSONContent,
  markdownBody: string,
  extensions: () => AnyExtension[],
): boolean {
  const scratch = new Editor({
    extensions: extensions(),
    content: markdownBody,
    contentType: 'markdown',
  })
  try {
    return meaningOf(content, true) === meaningKey(scratch, true)
  } finally {
    scratch.destroy()
  }
}

export function writesBackSame(
  editor: Editor,
  markdownBody: string,
  extensions: () => AnyExtension[],
): boolean {
  return contentWritesBack(editor.getJSON(), markdownBody, extensions)
}

export function verifyRoundTrip(
  editor: Editor,
  body: string,
  extensions: () => AnyExtension[],
): string | null {
  const json = editor.getJSON()
  if (opaqueRaws(json).some((raw) => !body.includes(raw))) return REFUSAL_ROUND_TRIP
  const formulas = mathRaws(json)
  const written = serializeBody(editor)
  for (const raw of formulas) {
    const before = formulaPrefixes(body, raw)
    const after = formulaPrefixes(written, raw)
    if (before.size === 0 || after.size === 0) return REFUSAL_ROUND_TRIP
    if ([...after].some((prefix) => !before.has(prefix))) return REFUSAL_ROUND_TRIP
  }
  return writesBackSame(editor, written, extensions) ? null : REFUSAL_ROUND_TRIP
}
