import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ArtifactPickerDialog } from './ArtifactPickerDialog'
import type { SessionRow } from './api'
import type { MediaUpload } from './mediaAccept'
import { DataFileDialog } from './DataFileDialog'
import { MediaDialog } from './MediaDialog'
import type { UploadAction } from './PlusMenu'
import { PreviousUploadsDialog } from './PreviousUploadsDialog'
import { StoreUploadDialog } from './StoreUploadDialog'
import type { ComposerAttachments } from './useComposerAttachments'
import { uploadsApi } from './uploadsApi'

const keep = (event: { stopPropagation: () => void }) => event.stopPropagation()

export const ComposerDialogs = ({
  action,
  api,
  brand,
  chatId,
  sessions,
  attachments,
  mediaUpload,
  onClose,
}: {
  action: UploadAction | null
  api: ApiClient
  brand: string
  chatId: string | null
  sessions: readonly SessionRow[]
  attachments: ComposerAttachments
  mediaUpload: MediaUpload | undefined
  onClose: () => void
}) => {
  const uploads = useMemo(() => uploadsApi(api), [api])
  if (!action) return null
  return (
    <div onDragEnter={keep} onDragOver={keep} onDragLeave={keep} onDrop={keep}>
      {action === 'data' && (
        <DataFileDialog brand={brand} attachments={attachments} onClose={onClose} />
      )}
      {action === 'media' && (
        <MediaDialog
          brand={brand}
          attachments={attachments}
          mediaUpload={mediaUpload}
          onClose={onClose}
        />
      )}
      {action === 'store' && <StoreUploadDialog api={api} brand={brand} onClose={onClose} />}
      {action === 'existing' && (
        <PreviousUploadsDialog
          uploads={uploads}
          attachments={attachments}
          chatId={chatId}
          sessions={sessions}
          brand={brand}
          onClose={onClose}
        />
      )}
      {action === 'artifact' && (
        <ArtifactPickerDialog
          uploads={uploads}
          attachments={attachments}
          brand={brand}
          onClose={onClose}
        />
      )}
    </div>
  )
}
