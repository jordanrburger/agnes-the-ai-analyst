import { Editor, type AnyExtension, type JSONContent } from '@tiptap/core'
import { collapseBlankRuns, tidyProse, findRefusal, REFUSAL_ROUND_TRIP } from './guard'
import { splitFrontMatter } from './frontMatter'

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

function meaningKey(editor: Editor): string {
  return JSON.stringify(withoutEmptyParagraphs(editor.getJSON(), true))
}

export function contentKey(editor: Editor): string {
  return meaningKey(editor)
}

export function serializeBody(editor: Editor): string {
  const manager = editor.markdown
  if (!manager) throw new Error('The Markdown extension is not loaded')
  const markdown = manager.serialize(withoutEmptyParagraphs(editor.getJSON()))
  const trimmed = tidyProse(collapseBlankRuns(markdown.replace(/^\n+/, '').replace(/\s+$/, '')))
  return trimmed ? `${trimmed}\n` : ''
}

export function composeMarkdown(frontMatter: string, editor: Editor): string {
  return frontMatter + serializeBody(editor)
}

function opaqueRaws(node: JSONContent, found: string[] = []): string[] {
  if (node.type === 'opaqueBlock') found.push(String(node.attrs?.raw ?? ''))
  for (const child of node.content ?? []) opaqueRaws(child, found)
  return found
}

export function verifyRoundTrip(
  editor: Editor,
  body: string,
  extensions: () => AnyExtension[],
): string | null {
  if (opaqueRaws(editor.getJSON()).some((raw) => !body.includes(raw))) return REFUSAL_ROUND_TRIP
  const scratch = new Editor({
    extensions: extensions(),
    content: serializeBody(editor),
    contentType: 'markdown',
  })
  try {
    return meaningKey(editor) === meaningKey(scratch) ? null : REFUSAL_ROUND_TRIP
  } finally {
    scratch.destroy()
  }
}
