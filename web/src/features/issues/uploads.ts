import { sessionFetch } from '../../api/sessionExpiry'
import { formatNumber } from '../../patterns/numberFormat'

export const MAX_UPLOADS = 5
export const MAX_UPLOAD_BYTES = 3_500_000
export const UPLOAD_CONTENT_TYPE = 'application/octet-stream'

function inMegabytes(bytes: number): string {
  return formatNumber(bytes / 1_000_000, { digits: 1 })
}

const INLINE_MEDIA_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/avif',
  'image/bmp',
])

export interface UploadResult {
  status: number
  body: unknown
}

export function isInlineImage(mediaType: string | null | undefined): boolean {
  return INLINE_MEDIA_TYPES.has(String(mediaType ?? '').toLowerCase())
}

export function uploadUrl(issueId: string, uploadId: string): string {
  return '/api/issues/' + encodeURIComponent(issueId) + '/uploads/' + encodeURIComponent(uploadId)
}

export function detailMessage(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object') {
    const record = detail as { message?: unknown; error?: unknown }
    if (typeof record.message === 'string' && record.message) return record.message
    if (typeof record.error === 'string' && record.error) return record.error
    return fallback
  }
  return typeof detail === 'string' && detail ? detail : fallback
}

export function refusalMessage(body: unknown, fallback: string): string {
  const message = detailMessage(body, fallback)
  const detail = (body as { detail?: unknown } | null)?.detail
  const hint =
    detail && typeof detail === 'object' ? (detail as { hint?: unknown }).hint : undefined
  return typeof hint === 'string' && hint ? message + ' ' + hint : message
}

export function validatePick(
  file: File,
  draftCount: number,
  maxBytes: number,
): { ok: true } | { ok: false; reason: string } {
  if (draftCount >= MAX_UPLOADS) {
    return { ok: false, reason: 'only ' + MAX_UPLOADS + ' files fit on one comment' }
  }
  if (!file.size) return { ok: false, reason: '"' + file.name + '" is empty' }
  if (file.size > maxBytes) {
    return {
      ok: false,
      reason: '"' + file.name + '" is over ' + inMegabytes(maxBytes) + ' MB, too large to attach.',
    }
  }
  return { ok: true }
}

async function readBody(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}

export async function uploadCommentFile(
  issueId: string,
  commentId: string,
  file: File,
  signal?: AbortSignal,
): Promise<UploadResult> {
  const url =
    '/api/issues/' +
    encodeURIComponent(issueId) +
    '/comments/' +
    encodeURIComponent(commentId) +
    '/uploads?filename=' +
    encodeURIComponent(file.name) +
    '&media_type=' +
    encodeURIComponent(file.type || '')
  const response = await sessionFetch(url, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': UPLOAD_CONTENT_TYPE },
    body: file,
    signal,
  })
  return { status: response.status, body: await readBody(response) }
}

export async function deleteCommentUpload(
  issueId: string,
  uploadId: string,
): Promise<UploadResult> {
  const response = await sessionFetch(uploadUrl(issueId, uploadId), {
    method: 'DELETE',
    credentials: 'include',
  })
  return {
    status: response.status,
    body: response.status === 204 ? null : await readBody(response),
  }
}
