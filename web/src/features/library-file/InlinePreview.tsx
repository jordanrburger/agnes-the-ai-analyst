import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { ResultTable } from '../../patterns/ResultTable'
import { ProseBlock } from '../../patterns/ProseView'
import { loadPreview } from '../chat/FilePreviewDialog'
import { FilePreviewBody, previewNote } from '../chat/FilePreviewBody'
import { parseDelimited, TABLE_PREVIEW_ROWS } from './delimited'

const MARKDOWN_TYPES = new Set(['md', 'markdown'])
const SEPARATORS: Record<string, string> = { csv: ',', tsv: '\t' }

export const previewUrl = (collectionId: string, fileId: string) =>
  `/api/collections/${encodeURIComponent(collectionId)}/files/${encodeURIComponent(fileId)}/preview`

export const InlinePreview = ({
  url,
  name,
  fileType,
}: {
  url: string
  name: string
  fileType: string
}) => {
  const preview = useQuery({
    queryKey: ['chat', 'file-preview', url],
    queryFn: () => loadPreview(url),
    retry: false,
    meta: { errorShownInline: true },
  })
  if (preview.isPending) return <StateView state="loading" message="Loading the file…" />
  if (preview.isError)
    return (
      <StateView
        state="failed"
        message="This file can’t be shown here. Download it to read it."
        action={
          <Button variant="secondary" size="small" onClick={() => void preview.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const data = preview.data
  const type = fileType.toLowerCase()
  const markdown = data.kind === 'text' && MARKDOWN_TYPES.has(type)
  const separator = data.kind === 'text' && data.source === 'file' ? SEPARATORS[type] : undefined
  const table = separator
    ? parseDelimited(data.text ?? '', separator, TABLE_PREVIEW_ROWS + 1)
    : null
  const [head, ...body] = table ?? []
  const tableNote =
    body.length > TABLE_PREVIEW_ROWS || data.truncated
      ? `Showing the first ${TABLE_PREVIEW_ROWS} rows.`
      : ''
  const markdownNote = data.truncated ? 'Showing the beginning of the file.' : ''
  const note = table ? tableNote : markdown ? markdownNote : previewNote(data)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {table && head ? (
        <ResultTable
          label={`Contents of ${name}`}
          columns={head}
          rows={body.slice(0, TABLE_PREVIEW_ROWS)}
          empty="This table has no rows."
        />
      ) : markdown ? (
        <ProseBlock source={data.text ?? ''} />
      ) : (
        <FilePreviewBody data={data} name={name} />
      )}
      {note && <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{note}</p>}
    </div>
  )
}
