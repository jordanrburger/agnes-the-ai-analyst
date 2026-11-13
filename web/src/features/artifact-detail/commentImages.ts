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

type Range = [number, number]

const FENCE = /^ {0,3}(`{3,}|~{3,})/

const inside = (ranges: Range[], at: number) =>
  ranges.some(([start, end]) => start <= at && at < end)

export function codeRanges(text: string): Range[] {
  const fences: Range[] = []
  let fence: string | null = null
  let opened = 0
  let offset = 0
  for (const line of text.split(/(?<=\n)/)) {
    const found = FENCE.exec(line)
    const run = found?.[1]
    if (fence === null) {
      if (run) {
        fence = run
        opened = offset
      }
    } else if (
      run &&
      run[0] === fence[0] &&
      run.length >= fence.length &&
      line.slice(found[0].length).trim() === ''
    ) {
      fences.push([opened, offset + line.length])
      fence = null
    }
    offset += line.length
  }
  if (fence !== null) fences.push([opened, text.length])
  const barriers = [
    ...[...text.matchAll(/\n[ \t]*(?=\n)/g)].map((blank) => blank.index ?? 0),
    ...fences.flat(),
  ]
  const paragraphOf = (at: number) => barriers.filter((edge) => edge <= at).length
  const runs: { start: number; end: number; opens: number; paragraph: number }[] = []
  for (const tick of text.matchAll(/`+/g)) {
    const start = tick.index ?? 0
    if (inside(fences, start)) continue
    let slashes = 0
    while (start - slashes > 0 && text[start - slashes - 1] === '\\') slashes += 1
    const end = start + tick[0].length
    runs.push({ start, end, opens: end - start - (slashes % 2), paragraph: paragraphOf(start) })
  }
  const spans: Range[] = []
  let index = 0
  while (index < runs.length) {
    const run = runs[index]
    if (!run) break
    let closing = -1
    for (let later = index + 1; later < runs.length && run.opens > 0; later += 1) {
      const next = runs[later]
      if (next && next.paragraph === run.paragraph && next.end - next.start === run.opens) {
        closing = later
        break
      }
    }
    const close = runs[closing]
    if (closing === -1 || !close) {
      index += 1
      continue
    }
    spans.push([run.end - run.opens, close.end])
    index = closing + 1
  }
  return [...fences, ...spans]
}

export function plainCommentImages(source: string): string {
  const code = codeRanges(source)
  return source.replace(IMAGE_MARKUP, (match: string, alt: string, offset: number) => {
    if (inside(code, offset)) return match
    const label = alt.split(/\s+/).filter(Boolean).join(' ')
    return label ? `[image: ${label}]` : '[image]'
  })
}

export function commentImageUrl(artifactId: string, threadId: string, sha256: string): string {
  return `/api/artifacts/${encodeURIComponent(artifactId)}/comments/${encodeURIComponent(threadId)}/images/${sha256}`
}

export function resolveCommentImages(source: string, artifactId: string, threadId: string): string {
  const code = codeRanges(source)
  return source.replace(
    MARKER_IN_IMAGE,
    (match: string, lead: string, sha: string, offset: number) =>
      inside(code, offset) ? match : `${lead}${commentImageUrl(artifactId, threadId, sha)}`,
  )
}

export function hasCommentImages(source: string | null | undefined): boolean {
  const text = source ?? ''
  const code = codeRanges(text)
  return [...text.matchAll(MARKER_IN_IMAGE)].some((found) => !inside(code, found.index ?? 0))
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
