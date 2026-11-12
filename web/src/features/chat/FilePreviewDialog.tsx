import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns'
import type { FilePreview } from './api'
import { FilePreviewBody, previewNote } from './FilePreviewBody'
import { followDownload, type PreviewTarget } from './sessionFiles'
import { sessionFetch } from '../../api/sessionExpiry'

export const loadPreview = async (url: string): Promise<FilePreview> => {
  const response = await sessionFetch(url, { credentials: 'same-origin' })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

export const FilePreviewDialog = ({
  target,
  onClose,
}: {
  target: PreviewTarget
  onClose: () => void
}) => {
  const preview = useQuery({
    queryKey: ['chat', 'file-preview', target.previewUrl],
    queryFn: () => loadPreview(target.previewUrl),
    retry: false,
    meta: { errorShownInline: true },
  })
  const note = preview.data ? previewNote(preview.data) : ''
  const meta = [(preview.data?.file_type ?? '').toUpperCase(), target.sizeLabel ?? '']
    .filter(Boolean)
    .join(' · ')
  return (
    <DialogShell
      open
      size="large"
      title={target.filename}
      body={meta || undefined}
      onDismiss={onClose}
      actions={
        <>
          {note && <p className="tw:m-0 tw:mr-auto tw:text-xs tw:text-muted-foreground">{note}</p>}
          {target.downloadHref && (
            <Button
              variant="secondary"
              onClick={() =>
                followDownload(target.downloadHref ?? '', target.downloadName ?? target.filename)
              }
            >
              Download
            </Button>
          )}
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      {preview.isPending ? (
        <StateView state="loading" message="Loading preview…" />
      ) : preview.isError ? (
        <StateView state="failed" message="The preview could not be loaded." />
      ) : (
        <FilePreviewBody data={preview.data} name={target.filename} />
      )}
    </DialogShell>
  )
}
