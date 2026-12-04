import { sessionFetch } from '../../api/sessionExpiry'
import { currentBrand } from '../../brand'
import { IMAGE_TYPES } from '../artifact-editor/images'

export const COMMENT_IMAGE_ACCEPT: Record<string, string[]> = {
  'image/png': ['.png'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/gif': ['.gif'],
  'image/webp': ['.webp'],
}

const MARKER_IN_IMAGE = /(!\[[^\]\n]{0,300}\]\(\s*<?)agnes-asset:([0-9a-f]{64})/g

const IMAGE_MARKUP =
  /!\[([^\]\n]{0,300})\]\(\s*<?agnes-asset:[0-9a-f]{64}>?(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?\s*\)/g

type Range = [number, number]

const FENCE = /^ {0,3}(`{3,}|~{3,})/

function inside(ranges: Range[], at: number): boolean {
  let low = 0
  let high = ranges.length - 1
  while (low <= high) {
    const middle = (low + high) >> 1
    const [start, end] = ranges[middle] as Range
    if (at < start) high = middle - 1
    else if (at >= end) low = middle + 1
    else return true
  }
  return false
}

function escaped(text: string, at: number): boolean {
  let slashes = 0
  while (at - slashes > 0 && text[at - slashes - 1] === '\\') slashes += 1
  return slashes % 2 === 1
}

function literal(text: string, code: Range[], at: number): boolean {
  return inside(code, at) || escaped(text, at)
}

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
  const spans: Range[] = []
  const ticks = /`+/g
  const blanks = /\n[ \t]*(?=\n)/g
  let blank: RegExpExecArray | null = null
  let blankSearched = false
  const nextBlank = (from: number) => {
    if (!blankSearched || (blank !== null && blank.index < from)) {
      blanks.lastIndex = from
      blank = blanks.exec(text)
      blankSearched = true
    }
    return blank
  }
  let pending = ticks.exec(text)
  for (const [regionStart, regionEnd] of [...fences, [text.length, text.length] as Range]) {
    let segment: Range[] = []
    let segmentEnd = -1
    while (pending && pending.index < regionStart) {
      if (pending.index >= segmentEnd) {
        pairTicks(text, segment, spans)
        segment = []
        const found = nextBlank(pending.index)
        segmentEnd = found && found.index < regionStart ? found.index : regionStart
      }
      segment.push([pending.index, pending.index + pending[0].length])
      pending = ticks.exec(text)
    }
    pairTicks(text, segment, spans)
    if (pending && pending.index < regionEnd) {
      ticks.lastIndex = regionEnd
      pending = ticks.exec(text)
    }
  }
  return [...fences, ...spans].sort((left, right) => left[0] - right[0])
}

function pairTicks(text: string, runs: Range[], spans: Range[]): void {
  const following: number[] = Array.from({ length: runs.length }, () => -1)
  const latest = new Map<number, number>()
  for (let position = runs.length - 1; position >= 0; position -= 1) {
    const [start, end] = runs[position] as Range
    following[position] = latest.get(end - start) ?? -1
    latest.set(end - start, position)
  }
  let byLength: Map<number, number[]> | null = null
  let index = 0
  while (index < runs.length) {
    const [start, end] = runs[index] as Range
    let width = end - start
    let closing = following[index] ?? -1
    if (start > 0 && text[start - 1] === '\\') {
      let slashes = 1
      while (start - slashes > 0 && text[start - slashes - 1] === '\\') slashes += 1
      if (slashes % 2) {
        width -= 1
        if (byLength === null) {
          const lengths = new Map<number, number[]>()
          runs.forEach(([runStart, runEnd], position) => {
            const list = lengths.get(runEnd - runStart) ?? []
            list.push(position)
            lengths.set(runEnd - runStart, list)
          })
          byLength = lengths
        }
        const candidates = byLength.get(width) ?? []
        let low = 0
        let high = candidates.length
        while (low < high) {
          const middle = (low + high) >> 1
          if ((candidates[middle] ?? 0) <= index) low = middle + 1
          else high = middle
        }
        closing = candidates[low] ?? -1
      }
    }
    const close = runs[closing]
    if (width === 0 || closing === -1 || !close) {
      index += 1
      continue
    }
    spans.push([end - width, close[1]])
    index = closing + 1
  }
}

export function plainCommentImages(source: string): string {
  const code = codeRanges(source)
  return source.replace(IMAGE_MARKUP, (match: string, alt: string, offset: number) => {
    if (literal(source, code, offset)) return match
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
      literal(source, code, offset)
        ? match
        : `${lead}${commentImageUrl(artifactId, threadId, sha)}`,
  )
}

export function hasCommentImages(source: string | null | undefined): boolean {
  const text = source ?? ''
  const code = codeRanges(text)
  return [...text.matchAll(MARKER_IN_IMAGE)].some((found) => !literal(text, code, found.index ?? 0))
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
    throw new Error(`${currentBrand().full} could not be reached to add the image. Try again.`)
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

export function removePlaceholder(text: string, placeholder: string): string {
  const at = text.indexOf(placeholder)
  if (at === -1) return text
  const before = text.slice(0, at).replace(/\n{1,2}$/, '')
  const after = text.slice(at + placeholder.length).replace(/^\n{1,2}/, '')
  return before && after ? `${before}\n\n${after}` : `${before}${after}`
}

export function insertAt(text: string, at: number, end: number, insert: string): string {
  const before = text.slice(0, at)
  const after = text.slice(end)
  const lead = !before || before.endsWith('\n\n') ? '' : before.endsWith('\n') ? '\n' : '\n\n'
  const trail = !after || after.startsWith('\n\n') ? '' : after.startsWith('\n') ? '\n' : '\n\n'
  return `${before}${lead}${insert}${trail}${after}`
}
