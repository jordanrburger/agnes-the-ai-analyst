import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import { IMAGE_TYPES } from './images'

export type AssetItem = components['schemas']['AssetItem']
export type MediaKind = 'image' | 'video' | 'audio'

export const ASSETS_OFF = 'artifact_knowledge_spaces_disabled'
export const ASSET_MARKER = /^agnes-asset:([0-9a-f]{64})$/

const MEDIA_TYPES: Record<string, MediaKind> = {
  'video/mp4': 'video',
  'video/webm': 'video',
  'audio/mpeg': 'audio',
  'audio/ogg': 'audio',
}

export const MEDIA_ACCEPT_TYPES: readonly string[] = [...IMAGE_TYPES, ...Object.keys(MEDIA_TYPES)]

export class AssetUploadError extends Error {
  constructor(
    message: string,
    readonly code: string,
  ) {
    super(message)
  }
}

export function assetHash(src: unknown): string | null {
  const found = typeof src === 'string' ? ASSET_MARKER.exec(src) : null
  return found?.[1] ?? null
}

export function isAssetMarker(src: unknown): boolean {
  return assetHash(src) !== null
}

export function assetMarker(sha256: string): string {
  return `agnes-asset:${sha256}`
}

export function previewUrl(artifactId: string, sha256: string): string {
  return `/api/artifacts/${encodeURIComponent(artifactId)}/assets/${sha256}/preview`
}

export function mediaKind(type: string): MediaKind | null {
  if ((IMAGE_TYPES as readonly string[]).includes(type)) return 'image'
  return MEDIA_TYPES[type] ?? null
}

function failure(status: number, text: string): AssetUploadError {
  let body: { error?: unknown; message?: unknown } = {}
  try {
    const parsed = JSON.parse(text) as { detail?: unknown }
    body = (
      parsed.detail && typeof parsed.detail === 'object' ? parsed.detail : parsed
    ) as typeof body
  } catch {
    body = {}
  }
  const code = typeof body.error === 'string' ? body.error : ''
  const message = typeof body.message === 'string' ? body.message : ''
  return new AssetUploadError(message || `The upload failed (HTTP ${status}).`, code)
}

export interface UploadInput {
  artifactId: string
  file: File
  csrfToken: string
  onProgress?: (fraction: number) => void
  createRequest?: () => XMLHttpRequest
  signal?: AbortSignal
}

export function uploadAsset({
  artifactId,
  file,
  csrfToken,
  onProgress,
  createRequest = () => new XMLHttpRequest(),
  signal,
}: UploadInput): Promise<AssetItem> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new AssetUploadError('The upload was cancelled.', 'aborted'))
      return
    }
    const request = createRequest()
    request.open('PUT', `/api/artifacts/${encodeURIComponent(artifactId)}/assets`)
    request.withCredentials = true
    request.setRequestHeader('X-CSRF-Token', csrfToken)
    request.setRequestHeader('Accept', 'application/json')
    request.setRequestHeader('Content-Type', 'application/octet-stream')
    request.setRequestHeader('X-Filename', encodeURIComponent(file.name))
    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total)
    }
    request.onerror = () =>
      reject(
        new AssetUploadError(`${currentBrand().full} could not be reached. Try again.`, 'network'),
      )
    request.onabort = () => reject(new AssetUploadError('The upload was cancelled.', 'aborted'))
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) {
        try {
          resolve(JSON.parse(request.responseText) as AssetItem)
        } catch {
          reject(new AssetUploadError('The upload finished but the answer was unreadable.', ''))
        }
        return
      }
      reject(failure(request.status, request.responseText))
    }
    signal?.addEventListener('abort', () => request.abort(), { once: true })
    request.send(file)
  })
}

export function altOf(file: File): string {
  return file.name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/[[\]]/g, '')
    .trim()
}
