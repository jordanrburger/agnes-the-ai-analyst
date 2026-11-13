import { Button } from '@keboola/design'
import { ImagePlus } from '@keboola/design/icons'
import { useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { useReplyFileDrop } from '../issues/useReplyFileDrop'
import {
  NOT_AN_IMAGE,
  imageAlt,
  insertAt,
  isCommentImage,
  pickImages,
  uploadCommentImage,
} from './commentImages'

export function useCommentImages({
  artifactId,
  csrfToken,
  fieldId,
  setBody,
}: {
  artifactId: string
  csrfToken: string
  fieldId: string
  setBody: Dispatch<SetStateAction<string>>
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const [uploading, setUploading] = useState(0)
  const counter = useRef(0)
  const dropZone = useRef<HTMLDivElement>(null)

  const add = (files: File[]) => {
    const images = files.filter(isCommentImage)
    if (images.length < files.length) setProblem(NOT_AN_IMAGE)
    if (images.length === 0) return
    const batch = images.map((file) => {
      counter.current += 1
      const alt = imageAlt(file)
      return { file, alt, placeholder: `![Uploading ${alt} ${counter.current}…]()` }
    })
    const field = document.getElementById(fieldId)
    const at = field instanceof HTMLTextAreaElement ? field.selectionStart : null
    const end = field instanceof HTMLTextAreaElement ? field.selectionEnd : null
    const block = batch.map((item) => item.placeholder).join('\n')
    setBody((previous) =>
      insertAt(previous, at ?? previous.length, end ?? at ?? previous.length, block),
    )
    if (images.length === files.length) setProblem(null)
    setUploading((count) => count + batch.length)
    for (const { file, alt, placeholder } of batch) {
      uploadCommentImage(artifactId, file, csrfToken)
        .then(({ marker }) =>
          setBody((previous) => previous.replace(placeholder, `![${alt}](${marker})`)),
        )
        .catch((error: unknown) => {
          setBody((previous) => previous.replace(placeholder, ''))
          setProblem(
            error instanceof Error ? error.message : 'The image could not be added. Try again.',
          )
        })
        .finally(() => setUploading((count) => count - 1))
    }
  }

  const drop = useReplyFileDrop(add, dropZone)
  return { add, problem, uploading: uploading > 0, form: drop.form }
}

export function AddImageButton({
  disabledReason,
  onFiles,
}: {
  disabledReason?: string
  onFiles: (files: File[]) => void
}) {
  return (
    <Button
      type="button"
      variant="invisible"
      disabled={Boolean(disabledReason)}
      disabledReason={disabledReason}
      onClick={() => pickImages(onFiles)}
    >
      <ImagePlus aria-hidden size={16} />
      Add image
    </Button>
  )
}
