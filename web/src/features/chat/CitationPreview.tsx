import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { SidePanelSection } from '../../patterns/SidePanel'
import type { FilePreview } from './api'
import type { PreviewTarget } from './sessionFiles'
import { sessionFetch } from '../../api/sessionExpiry'

const loadPreview = async (url: string): Promise<FilePreview> => {
  const response = await sessionFetch(url, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

export const CitationPreview = ({
  url,
  title,
  onOpen,
}: {
  url: string
  title: string
  onOpen: (target: PreviewTarget) => void
}) => {
  const preview = useQuery({
    queryKey: ['chat', 'citation-preview', url],
    queryFn: () => loadPreview(url),
    retry: false,
    meta: { errorShownInline: true },
  })
  if (preview.isPending) return <StateView state="loading" message="Loading the text…" />
  const data = preview.data
  if (preview.isError || !data) {
    return (
      <p role="status" className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Could not load the preview.
      </p>
    )
  }
  const text = data.text ?? ''
  const openable = data.kind !== 'none' && data.kind !== 'text'
  const body = (
    <>
      {text ? (
        <>
          <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:rounded-md tw:border tw:border-border tw:p-3 tw:text-sm">
            <code>{text}</code>
          </pre>
          {data.truncated && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Showing the beginning of this file.
            </p>
          )}
        </>
      ) : (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {data.reason || 'This file opens in the full preview.'}
        </p>
      )}
      {openable && (
        <Button
          variant="secondary"
          size="small"
          onClick={() => onOpen({ previewUrl: url, filename: title })}
        >
          Open the preview
        </Button>
      )}
    </>
  )
  return text ? (
    <SidePanelSection title="Preview">{body}</SidePanelSection>
  ) : (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">{body}</div>
  )
}
