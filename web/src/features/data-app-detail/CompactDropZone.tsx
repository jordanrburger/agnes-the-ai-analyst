import { FileUpload } from '@keboola/design'
import { Upload } from '@keboola/design/icons'

export function CompactDropZone({ inputId, hint }: { inputId: string; hint?: string }) {
  return (
    <FileUpload.DropZone inputId={inputId} style={{ padding: '8px 12px', minHeight: 40 }}>
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 8,
          fontSize: 13,
          color: 'var(--ds-text-muted)',
        }}
      >
        <Upload aria-hidden size={14} />
        {hint ?? 'Drag a file here or click to browse'}
      </span>
    </FileUpload.DropZone>
  )
}
