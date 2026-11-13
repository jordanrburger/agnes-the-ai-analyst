import { Button } from '@keboola/design'
import { ImagePlus } from '@keboola/design/icons'
import { useRef, useState, type ComponentProps, type Dispatch, type SetStateAction } from 'react'
import { useReplyFileDrop } from '../issues/useReplyFileDrop'
import {
  NOT_AN_IMAGE,
  imageAlt,
  insertAt,
  isCommentImage,
  pickImages,
  removePlaceholder,
  uploadCommentImage,
} from './commentImages'

const UPLOADS_AT_ONCE = 2

export function useCommentImages({
  artifactId,
  csrfToken,
  fieldId,
  setBody,
  busy = null,
}: {
  artifactId: string
  csrfToken: string
  fieldId: string
  setBody: Dispatch<SetStateAction<string>>
  busy?: string | null
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const [uploading, setUploading] = useState(0)
  const counter = useRef(0)
  const dropZone = useRef<HTMLDivElement>(null)

  const queue = useRef<{ file: File; alt: string; placeholder: string }[]>([])
  const running = useRef(0)

  const pump = () => {
    while (running.current < UPLOADS_AT_ONCE && queue.current.length > 0) {
      const next = queue.current.shift()
      if (!next) return
      const { file, alt, placeholder } = next
      running.current += 1
      uploadCommentImage(artifactId, file, csrfToken)
        .then(({ marker }) =>
          setBody((previous) => previous.replace(placeholder, `![${alt}](${marker})`)),
        )
        .catch((error: unknown) => {
          setBody((previous) => removePlaceholder(previous, placeholder))
          setProblem(
            error instanceof Error ? error.message : 'The image could not be added. Try again.',
          )
        })
        .finally(() => {
          running.current -= 1
          setUploading((count) => count - 1)
          pump()
        })
    }
  }

  const add = (files: File[]) => {
    if (busy) {
      setProblem(busy)
      return
    }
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
    const block = batch.map((item) => item.placeholder).join('\n\n')
    setBody((previous) =>
      insertAt(previous, at ?? previous.length, end ?? at ?? previous.length, block),
    )
    if (images.length === files.length) setProblem(null)
    setUploading((count) => count + batch.length)
    queue.current.push(...batch)
    pump()
  }

  const drop = useReplyFileDrop(add, dropZone)
  return { add, problem, uploading: uploading > 0, form: drop.form }
}

export function AddImageButton({
  disabledReason,
  onFiles,
  size,
}: {
  disabledReason?: string
  onFiles: (files: File[]) => void
  size?: ComponentProps<typeof Button>['size']
}) {
  return (
    <Button
      type="button"
      variant="invisible"
      size={size}
      disabled={Boolean(disabledReason)}
      disabledReason={disabledReason}
      onClick={() => pickImages(onFiles)}
    >
      <ImagePlus aria-hidden size={16} />
      Add image
    </Button>
  )
}
