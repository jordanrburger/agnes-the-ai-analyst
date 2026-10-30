import { FileUpload } from '@keboola/design'
import { fieldId } from './useSkillBuilder'

export function DropZone({
  lead,
  notes,
  onFile,
}: {
  lead: string
  notes: string[]
  onFile: (file: File) => void
}) {
  return (
    <FileUpload
      data-skb-drop
      maxFiles={1}
      onFilesChange={(files) => {
        const file = files[0]
        if (file) onFile(file)
      }}
    >
      <FileUpload.DropZone inputId={fieldId('content')}>
        <p className="tw:m-0 tw:font-medium">{lead}</p>
        {notes.map((note) => (
          <p key={note} className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {note}
          </p>
        ))}
      </FileUpload.DropZone>
    </FileUpload>
  )
}
