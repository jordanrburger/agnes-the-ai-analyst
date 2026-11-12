import { Button } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { MAX_UPLOAD_BYTES, mediaKindFor } from './attachments'
import { acceptMap, type MediaUpload } from './mediaAccept'
import type { ComposerAttachments } from './useComposerAttachments'
import { UploadDropZone } from './UploadDropZone'
import { mediaUploadError } from './uploadCopy'

export const MediaDialog = ({
  brand,
  attachments,
  mediaUpload,
  onClose,
}: {
  brand: string
  attachments: ComposerAttachments
  mediaUpload: MediaUpload | undefined
  onClose: () => void
}) => {
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    if (!file) return
    setError('')
    setBusy(true)
    try {
      const result = await attachments.uploadFromDialog(file, mediaKindFor(file.name, file.type))
      if (!result) return
      toast.success(result.hint || 'File uploaded to your workspace.', { timeout: 5000 })
      onClose()
    } catch (failure: unknown) {
      setError(mediaUploadError(brand, failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Upload image or document"
      onDismiss={onClose}
      error={error}
      body={
        <>
          <p>Land in your workspace so {brand} can read them in this conversation. Max 20 MB.</p>
          <p>This file is only available in this conversation.</p>
        </>
      }
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy}
            disabledReason={file ? undefined : 'Choose a file first.'}
            onClick={() => void submit()}
          >
            {busy ? 'Uploading…' : 'Upload'}
          </Button>
        </>
      }
    >
      <UploadDropZone
        id="chat-media-file"
        accept={mediaUpload ? acceptMap(mediaUpload.accept) : undefined}
        maxSize={MAX_UPLOAD_BYTES}
        file={file}
        hint={`${mediaUpload?.hint ?? 'Images and documents'} · Max 20 MB`}
        disabled={busy}
        onFile={(chosen) => {
          setError('')
          setFile(chosen)
        }}
        onRejected={setError}
      />
    </DialogShell>
  )
}
