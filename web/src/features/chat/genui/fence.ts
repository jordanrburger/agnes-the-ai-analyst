import { parseView, VIEW_LANGUAGE, type ViewBlock } from './schema'

const SEALED = new RegExp(`^\\s*(\`{3,}|~{3,})${VIEW_LANGUAGE}[^\\n]*\\n([\\s\\S]*?)\\n\\1\\s*$`)
const ANY = new RegExp(
  `(^|\\n)(\`{3,}|~{3,})${VIEW_LANGUAGE}[^\\n]*\\n([\\s\\S]*?)\\n\\2(?=[ \\t]*(\\n|$))`,
  'g',
)
const OPENING = new RegExp(`(^|\\n)(\`{3,}|~{3,})${VIEW_LANGUAGE}[^\\n]*(\\n|$)`, 'g')

export const fencedViewOf = (block: string): string | null => SEALED.exec(block)?.[2] ?? null

export type ViewSplit = { kind: 'text'; text: string } | { kind: 'view'; source: string }

export const splitViews = (text: string): ViewSplit[] => {
  const pieces: ViewSplit[] = []
  let at = 0
  for (const match of text.matchAll(ANY)) {
    const start = (match.index ?? 0) + (match[1]?.length ?? 0)
    const before = text.slice(at, start)
    if (before.trim()) pieces.push({ kind: 'text', text: before })
    pieces.push({ kind: 'view', source: match[3] ?? '' })
    at = (match.index ?? 0) + match[0].length
  }
  const rest = text.slice(at)
  if (rest.trim() || pieces.length === 0) pieces.push({ kind: 'text', text: rest })
  return pieces
}

export const hasOpenView = (text: string): boolean => {
  const closed = [...text.matchAll(ANY)].length
  const opened = [...text.matchAll(OPENING)].length
  return opened > closed
}

export const viewKeyOf = (source: string): string => {
  let hash = 5381
  for (let i = 0; i < source.length; i += 1) hash = ((hash << 5) + hash + source.charCodeAt(i)) | 0
  return (hash >>> 0).toString(36)
}

const showsFigures = (blocks: readonly ViewBlock[]): boolean =>
  blocks.some((block) =>
    block.type === 'tabs'
      ? block.tabs.some((tab) => showsFigures(tab.blocks))
      : block.type === 'section'
        ? showsFigures(block.blocks)
        : block.type === 'metrics',
  )

export const viewShowsFigures = (text: string): boolean =>
  splitViews(text).some((piece) => {
    if (piece.kind !== 'view') return false
    const parsed = parseView(piece.source)
    return parsed !== null && showsFigures(parsed.view.blocks)
  })
