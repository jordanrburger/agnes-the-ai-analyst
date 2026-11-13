import { FileUpload } from '@keboola/design'
import { useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { useReplyFileDrop } from '../issues/useReplyFileDrop'
import {
  COMMENT_IMAGE_ACCEPT,
  NOT_AN_IMAGE,
  imageAlt,
  insertAt,
  isCommentImage,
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
    for (const file of files) {
      if (!isCommentImage(file)) {
        setProblem(NOT_AN_IMAGE)
        continue
      }
      counter.current += 1
      const alt = imageAlt(file)
      const placeholder = `![Uploading ${alt} ${counter.current}…]()`
      const field = document.getElementById(fieldId)
      const at = field instanceof HTMLTextAreaElement ? field.selectionStart : null
      const end = field instanceof HTMLTextAreaElement ? field.selectionEnd : null
      setBody((previous) =>
        insertAt(previous, at ?? previous.length, end ?? at ?? previous.length, placeholder),
      )
      setProblem(null)
      setUploading((count) => count + 1)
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
  const reject = () => setProblem(NOT_AN_IMAGE)
  return { add, reject, problem, uploading: uploading > 0, dropZone, form: drop.form }
}

export function CommentImageDrop({
  inputId,
  disabled,
  onFiles,
  onRejected,
}: {
  inputId: string
  disabled: boolean
  onFiles: (files: File[]) => void
  onRejected: () => void
}) {
  return (
    <FileUpload
      multiple
      accept={COMMENT_IMAGE_ACCEPT}
      disabled={disabled}
      onFilesChange={onFiles}
      onFilesRejected={(rejections) => {
        if (rejections.length > 0) onRejected()
      }}
    >
      <FileUpload.DropZone inputId={inputId}>
        Add an image: click to browse, drop it here, or paste a screenshot into the comment
      </FileUpload.DropZone>
    </FileUpload>
  )
}
