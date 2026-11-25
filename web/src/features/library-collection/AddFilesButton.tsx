import { Button } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { pickFiles } from './pickFiles'

export const AddFilesButton = ({
  busy,
  onFiles,
}: {
  busy: boolean
  onFiles: (files: File[]) => void
}) => (
  <Button type="button" disabled={busy} onClick={() => pickFiles(onFiles)}>
    <Upload aria-hidden className="tw:size-4" />
    {busy ? 'Uploading…' : 'Add files'}
  </Button>
)
