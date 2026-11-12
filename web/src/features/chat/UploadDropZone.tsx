import { FileUpload, FormGroup, type FileUploadAccept } from '@keboola/design'

export const UploadDropZone = ({
  id,
  accept,
  maxSize,
  file,
  hint,
  disabled,
  onFile,
  onRejected,
}: {
  id: string
  accept?: FileUploadAccept
  maxSize: number
  file: File | null
  hint: string
  disabled: boolean
  onFile: (file: File) => void
  onRejected: (message: string) => void
}) => (
  <FormGroup>
    <FileUpload
      accept={accept}
      maxSize={maxSize}
      multiple={false}
      maxFiles={1}
      disabled={disabled}
      onFilesChange={(chosen) => {
        const first = chosen[0]
        if (first) onFile(first)
      }}
      onFilesRejected={(rejections) => {
        const first = rejections[0]
        if (!first) return
        const code = first.errors[0]?.code
        onRejected(
          code === 'file-too-large'
            ? `${first.file.name} is over the ${Math.round(maxSize / (1024 * 1024))} MB limit.`
            : `${first.file.name} is not an accepted file type.`,
        )
      }}
    >
      <FileUpload.DropZone inputId={id} />
      {file && <FileUpload.FileList files={[file]} />}
    </FileUpload>
    <FormGroup.Help>{hint}</FormGroup.Help>
  </FormGroup>
)
