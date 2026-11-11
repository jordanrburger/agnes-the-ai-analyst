import {
  altOf,
  ASSETS_OFF,
  assetMarker,
  AssetUploadError,
  mediaKind,
  uploadAsset,
  type AssetItem,
} from './assets'
import { prepareImage, type PreparedImage } from './images'
import type { Settled } from './pendingUpload'

export const NEEDS_SAVED_DOCUMENT =
  'Video and audio can be added once the document is saved as an artifact.'
export const FILE_TYPE_ERROR =
  'Only PNG, JPEG, GIF and WebP images, MP4 and WebM video, and MP3 and Ogg audio can be added.'

export interface FileDeps {
  artifactId: string | null
  csrfToken: string
  assetsOff: { current: boolean }
  upload?: (input: {
    artifactId: string
    file: File
    csrfToken: string
    onProgress: (fraction: number) => void
    signal?: AbortSignal
  }) => Promise<AssetItem>
  prepare?: (file: File) => Promise<PreparedImage>
  begin: (label: string) => string
  settle: (id: string, settled: Settled) => void
  signal?: (id: string) => AbortSignal
  alive?: (id: string) => boolean
  progress: (name: string, fraction: number) => () => void
  fail: (text: string) => void
}

export async function addFiles(
  files: readonly File[],
  deps: FileDeps,
  alt?: string,
): Promise<void> {
  const upload = deps.upload ?? uploadAsset
  const prepare = deps.prepare ?? prepareImage
  const queued: { file: File; id: string }[] = []
  for (const file of files) {
    if (mediaKind(file.type) === null) deps.fail(FILE_TYPE_ERROR)
    else queued.push({ file, id: deps.begin(file.name) })
  }
  for (const { file, id } of queued) {
    if (deps.alive && !deps.alive(id)) {
      deps.settle(id, null)
      continue
    }
    let settled: Settled = null
    try {
      settled = await place(file, deps, upload, prepare, alt, deps.signal?.(id))
    } catch (error) {
      deps.fail(error instanceof Error ? error.message : `Could not add ${file.name}.`)
    } finally {
      deps.settle(id, settled)
    }
  }
}

async function place(
  file: File,
  deps: FileDeps,
  upload: NonNullable<FileDeps['upload']>,
  prepare: NonNullable<FileDeps['prepare']>,
  alt?: string,
  signal?: AbortSignal,
): Promise<Settled> {
  const kind = mediaKind(file.type)
  if (deps.artifactId && !deps.assetsOff.current) {
    const stop = deps.progress(file.name, 0)
    try {
      const item = await upload({
        artifactId: deps.artifactId,
        file,
        csrfToken: deps.csrfToken,
        onProgress: (fraction) => deps.progress(file.name, fraction),
        signal,
      })
      const marker = assetMarker(item.sha256)
      return item.media_class === 'image'
        ? { image: { src: marker, alt: alt || altOf(file) } }
        : { link: { href: marker, text: altOf(file) || file.name } }
    } catch (error) {
      if (error instanceof AssetUploadError && error.code === 'aborted') {
        return null
      }
      if (error instanceof AssetUploadError && error.code === ASSETS_OFF) {
        deps.assetsOff.current = true
      } else {
        throw error
      }
    } finally {
      stop()
    }
  }
  if (kind !== 'image') {
    deps.fail(NEEDS_SAVED_DOCUMENT)
    return null
  }
  const image = await prepare(file)
  if ('error' in image) {
    deps.fail(image.error)
    return null
  }
  return { image: { src: image.src, alt: alt || image.alt } }
}
