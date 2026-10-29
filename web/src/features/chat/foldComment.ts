import type { ArtifactsApi } from './artifactsApi'

const LABEL_MAX = 80
const ID_SHAPE = /^[A-Za-z0-9_-]{1,64}$/

export interface FoldComment {
  id?: string | null
  kind?: string | null
  title?: string | null
  body?: string | null
  selector?: Record<string, unknown> | null
  status?: string | null
}

export interface FoldPrefill {
  text: string
  label: string
}

const shorten = (text: string): string => {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length <= LABEL_MAX ? flat : `${flat.slice(0, LABEL_MAX)}…`
}

export const commentLabel = (comment: FoldComment): string => {
  if (comment.kind === 'passage') {
    const exact = comment.selector?.exact
    return shorten(typeof exact === 'string' ? exact : '') || 'Passage comment'
  }
  if (typeof comment.title === 'string' && comment.title.trim()) return shorten(comment.title)
  const firstLine = (comment.body ?? '').trim().split('\n')[0] ?? ''
  return shorten(firstLine.replace(/^#+\s*/, '')) || 'Document comment'
}

export const foldCommentPrompt = (id: string): string =>
  `Incorporate comment ${id} into a new version of this document. ` +
  'Keep everything else unchanged, show me what you changed, and after publishing mark that ' +
  'comment as addressed in the new version.'

export const loadFoldPrefill = async (
  artifacts: ArtifactsApi,
  ref: string,
  commentId: string,
): Promise<FoldPrefill | null> => {
  if (!ID_SHAPE.test(ref) || !ID_SHAPE.test(commentId)) return null
  try {
    const resolved = await artifacts.artifactIdOf(ref)
    const artifactId = resolved && ID_SHAPE.test(resolved) ? resolved : ref
    const comment = await artifacts.comment(artifactId, commentId)
    if (!comment || typeof comment.id !== 'string' || comment.status !== 'open') return null
    return { text: foldCommentPrompt(comment.id), label: commentLabel(comment) }
  } catch {
    return null
  }
}
