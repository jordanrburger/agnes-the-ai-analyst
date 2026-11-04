import {
  altOf,
  ASSETS_OFF,
  assetMarker,
  AssetUploadError,
  mediaKind,
  uploadAsset,
  type AssetItem,
} from './assets'
import { IMAGE_TYPE_ERROR, prepareImage, type PreparedImage } from './images'

export const NEEDS_SAVED_DOCUMENT =
  'Video and audio can be added once the document is saved as an artifact.'

export interface FileDeps {
  artifactId: string | null
  csrfToken: string
  assetsOff: { current: boolean }
  upload?: (input: {
    artifactId: string
    file: File
    csrfToken: string
    onProgress: (fraction: number) => void
  }) => Promise<AssetItem>
  prepare?: (file: File) => Promise<PreparedImage>
  insertImage: (image: { src: string; alt: string }) => void
  insertLink: (link: { href: string; text: string }) => void
  progress: (name: string, fraction: number) => () => void
  fail: (text: string) => void
}

export async function addFiles(files: readonly File[], deps: FileDeps): Promise<void> {
  const upload = deps.upload ?? uploadAsset
  const prepare = deps.prepare ?? prepareImage
  for (const file of files) {
    const kind = mediaKind(file.type)
    if (kind === null) {
      deps.fail(IMAGE_TYPE_ERROR)
      continue
    }
    if (deps.artifactId && !deps.assetsOff.current) {
      const stop = deps.progress(file.name, 0)
      try {
        const item = await upload({
          artifactId: deps.artifactId,
          file,
          csrfToken: deps.csrfToken,
          onProgress: (fraction) => deps.progress(file.name, fraction),
        })
        stop()
        const marker = assetMarker(item.sha256)
        if (kind === 'image') deps.insertImage({ src: marker, alt: altOf(file) })
        else deps.insertLink({ href: marker, text: altOf(file) || file.name })
        continue
      } catch (error) {
        stop()
        if (error instanceof AssetUploadError && error.code === ASSETS_OFF) {
          deps.assetsOff.current = true
        } else {
          deps.fail(
            error instanceof Error ? error.message : `Could not upload ${file.name}.`,
          )
          continue
        }
      }
    }
    if (kind !== 'image') {
      deps.fail(NEEDS_SAVED_DOCUMENT)
      continue
    }
    const image = await prepare(file)
    if ('error' in image) deps.fail(image.error)
    else deps.insertImage({ src: image.src, alt: image.alt })
  }
}
