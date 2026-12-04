import { Button, FileUpload } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useState } from 'react'
import type { CollectionPage } from './types'
import { filesCount, isSingle } from './words'
import { useBrand } from '../../brand'

export interface AddFilesProps {
  page: CollectionPage
  busy: boolean
  onUpload: (files: File[]) => Promise<void>
}

export const AddFiles = ({ page, busy, onUpload }: AddFilesProps) => {
  const brand = useBrand()
  const [files, setFiles] = useState<File[]>([])
  if (page.source_managed_by) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm tw:text-muted-foreground">
        <p className="tw:m-0">
          Content here is managed by the <strong>{page.source_managed_by}</strong> source connection
          — files arrive through its pipeline, not manual upload. To hand-manage this collection,
          unselect its scope in the connect wizard first.
        </p>
        {page.sharepoint_visible_to && page.sharepoint_visible_to.length > 0 && (
          <p
            className="tw:m-0"
            title={`From SharePoint's own permissions, captured periodically by the sharepoint-acl-sync job. ${brand.full}'s own access for this collection may differ (see Sharing) unless this scope's access mode is mirrored.`}
          >
            In SharePoint, this folder is visible to:{' '}
            {page.sharepoint_visible_to.map((name, index) => (
              <span key={`${name}-${index}`}>
                <strong>{name}</strong>
                {index < (page.sharepoint_visible_to?.length ?? 0) - 1 ? ', ' : ''}
              </span>
            ))}
            .
          </p>
        )}
      </div>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <FileUpload
        multiple
        disabled={busy}
        onFilesChange={setFiles}
        className="tw:flex tw:flex-col tw:gap-2"
      >
        <FileUpload.DropZone id="lib-drop" inputId="lib-files" aria-label="Files to upload">
          <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
          <p className="tw:m-0 tw:text-sm">
            <strong>Drop files here</strong> or click to choose
          </p>
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            PDF, Office, CSV/Excel, images — indexed automatically
          </p>
        </FileUpload.DropZone>
        <FileUpload.FileList
          files={files}
          onRemove={(_file, index) => setFiles(files.filter((_f, i) => i !== index))}
        />
      </FileUpload>
      <div className="tw:flex tw:items-center tw:justify-end tw:gap-2">
        {files.length > 0 && (
          <span className="tw:text-sm tw:text-muted-foreground">
            {filesCount(files.length)} ready
          </span>
        )}
        <Button
          id="lib-upload-btn"
          type="button"
          variant="primary"
          disabled={busy}
          disabledReason={files.length === 0 ? 'Choose files to upload.' : undefined}
          onClick={() => void onUpload(files).then(() => setFiles([]))}
        >
          {busy ? 'Uploading…' : 'Upload'}
        </Button>
      </div>
      {isSingle(page) && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Adding more files turns this file into a <strong>collection</strong> — it keeps its name
          and sharing, and every file stays searchable.
        </p>
      )}
    </div>
  )
}
