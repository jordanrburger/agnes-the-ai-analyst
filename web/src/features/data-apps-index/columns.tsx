import { fromMarkdown } from 'mdast-util-from-markdown'
import { gfmFromMarkdown } from 'mdast-util-gfm'
import { gfm } from 'micromark-extension-gfm'
import { appState } from '../data-app-detail/present'
import type { DataAppRow } from './types'
import { hostingWord, LINKED } from './state'
import { StatusMark } from '../../patterns/StatusMark'

export function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Muted>—</Muted>
  return <StatusMark {...appState(row)} />
}

function Muted({ children }: { children: string }) {
  return <span className="tw:text-muted-foreground">{children}</span>
}

interface MarkdownNode {
  type: string
  value?: unknown
  alt?: string | null
  children?: MarkdownNode[]
}

const BLOCK_PARENTS = new Set(['root', 'blockquote', 'list', 'listItem', 'table', 'tableRow'])

function markdownText(node: MarkdownNode): string {
  if (typeof node.value === 'string') return node.value
  if (node.type === 'image' || node.type === 'imageReference') return node.alt ?? ''
  if (node.type === 'break') return ' '
  if (node.type === 'footnoteDefinition') return ''
  const parts = (node.children ?? []).map(markdownText)
  return parts.join(BLOCK_PARENTS.has(node.type) ? ' ' : '')
}

export function plainDescription(source: string | null | undefined): string {
  const tree = fromMarkdown(source ?? '', {
    extensions: [gfm()],
    mdastExtensions: [gfmFromMarkdown()],
  })
  return markdownText(tree).replace(/\s+/g, ' ').trim()
}

export function stateLabel(row: DataAppRow): string {
  return row.kind === 'linked' ? hostingWord(LINKED) : appState(row).label
}
