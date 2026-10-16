import {
  FileUpload,
  FormGroup,
  Label,
  type FileUploadAccept,
  type FileUploadRejection,
} from '@keboola/design'
import { useState } from 'react'

export interface FileFieldProps {
  id: string
  label: string
  accept: FileUploadAccept
  maxSize?: number
  multiple?: boolean
  files: File[]
  hint: string
  disabled: boolean
  onChange: (files: File[]) => void
}

function rejection({ file, errors }: FileUploadRejection): string {
  const code = errors[0]?.code
  if (code === 'file-invalid-type') return `${file.name} is not an accepted file type.`
  if (code === 'file-too-large') return `${file.name} is too large.`
  return `${file.name} cannot be used.`
}

/** A labelled drop zone holding one file, or several when `multiple`. */
export function FileField({
  id,
  label,
  accept,
  maxSize,
  multiple = false,
  files,
  hint,
  disabled,
  onChange,
}: FileFieldProps) {
  const [rejected, setRejected] = useState<string[]>([])
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <FileUpload
        accept={accept}
        maxSize={maxSize}
        multiple={multiple}
        maxFiles={multiple ? undefined : 1}
        disabled={disabled}
        onFilesChange={(chosen) => {
          if (chosen.length === 0) return
          setRejected([])
          onChange(multiple ? [...files, ...chosen] : chosen.slice(0, 1))
        }}
        onFilesRejected={(rejections) => setRejected(rejections.map(rejection))}
      >
        <FileUpload.DropZone inputId={id} />
        {files.length > 0 && (
          <FileUpload.FileList
            files={files}
            onRemove={(file) => onChange(files.filter((kept) => kept !== file))}
          />
        )}
      </FileUpload>
      <FormGroup.Help>{hint}</FormGroup.Help>
      <FormGroup.Error errors={rejected} />
    </FormGroup>
  )
}
