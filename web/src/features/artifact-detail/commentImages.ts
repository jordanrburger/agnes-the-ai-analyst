import { sessionFetch } from '../../api/sessionExpiry'
import { IMAGE_TYPES } from '../artifact-editor/images'

export const COMMENT_IMAGE_ACCEPT: Record<string, string[]> = {
  'image/png': ['.png'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/gif': ['.gif'],
  'image/webp': ['.webp'],
}

const MARKER_IN_IMAGE = /(!\[[^\]\n]{0,300}\]\(\s*<?)agnes-asset:([0-9a-f]{64})/g

const IMAGE_MARKUP = /!\[([^\]\n]{0,300})\]\(\s*<?agnes-asset:[0-9a-f]{64}>?(?:\s+"[^"\n]*")?\s*\)/g

export function plainCommentImages(source: string): string {
  return source.replace(IMAGE_MARKUP, (_match, alt: string) => {
    const label = alt.split(/\s+/).filter(Boolean).join(' ')
    return label ? `[image: ${label}]` : '[image]'
  })
}

export function commentImageUrl(artifactId: string, threadId: string, sha256: string): string {
  return `/api/artifacts/${encodeURIComponent(artifactId)}/comments/${encodeURIComponent(threadId)}/images/${sha256}`
}

export function resolveCommentImages(source: string, artifactId: string, threadId: string): string {
  return source.replace(
    MARKER_IN_IMAGE,
    (_match, lead: string, sha: string) => `${lead}${commentImageUrl(artifactId, threadId, sha)}`,
  )
}

export function hasCommentImages(source: string | null | undefined): boolean {
  return new RegExp(MARKER_IN_IMAGE.source).test(source ?? '')
}

export function pickImages(onFiles: (files: File[]) => void): void {
  const input = document.createElement('input')
  input.type = 'file'
  input.multiple = true
  input.accept = Object.keys(COMMENT_IMAGE_ACCEPT).join(',')
  input.addEventListener('change', () => {
    const files = Array.from(input.files ?? [])
    if (files.length) onFiles(files)
  })
  input.click()
}

export function isCommentImage(file: File): boolean {
  return (IMAGE_TYPES as readonly string[]).includes(file.type)
}

export function imageAlt(file: File): string {
  const name = file.name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/[[\]()<>\r\n]/g, '')
    .trim()
  return name || 'image'
}

export const NOT_AN_IMAGE = 'Only PNG, JPEG, GIF and WebP images can be added to a comment.'

function uploadProblem(status: number, text: string): string {
  let body: { error?: unknown } = {}
  try {
    const parsed = JSON.parse(text) as { detail?: unknown }
    body = (
      parsed.detail && typeof parsed.detail === 'object' ? parsed.detail : parsed
    ) as typeof body
  } catch {
    body = {}
  }
  if (body.error === 'image_too_large' || status === 413)
    return 'That image is too big for a comment. Add a smaller one.'
  if (body.error === 'not_an_image') return NOT_AN_IMAGE
  if (body.error === 'artifact_knowledge_spaces_disabled')
    return 'Images cannot be added to comments on this instance.'
  if (status === 403) return 'You can no longer comment on this artifact.'
  return 'The image could not be added. Try again.'
}

export async function uploadCommentImage(
  artifactId: string,
  file: File,
  csrfToken: string,
): Promise<{ marker: string }> {
  let response: Response
  try {
    response = await sessionFetch(
      `/api/artifacts/${encodeURIComponent(artifactId)}/comment-images`,
      {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/octet-stream',
          'X-CSRF-Token': csrfToken,
          Accept: 'application/json',
        },
        body: file,
      },
    )
  } catch {
    throw new Error('Agnes could not be reached to add the image. Try again.')
  }
  const text = await response.text()
  if (!response.ok) throw new Error(uploadProblem(response.status, text))
  try {
    const parsed = JSON.parse(text) as { marker?: unknown }
    if (typeof parsed.marker === 'string') return { marker: parsed.marker }
  } catch {
    throw new Error('The image could not be added. Try again.')
  }
  throw new Error('The image could not be added. Try again.')
}

export function insertAt(text: string, at: number, end: number, insert: string): string {
  const before = text.slice(0, at)
  const after = text.slice(end)
  const lead = !before || before.endsWith('\n\n') ? '' : before.endsWith('\n') ? '\n' : '\n\n'
  const trail = !after || after.startsWith('\n\n') ? '' : after.startsWith('\n') ? '\n' : '\n\n'
  return `${before}${lead}${insert}${trail}${after}`
}
