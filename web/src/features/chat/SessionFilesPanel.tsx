import { RefreshCwIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { ResourceChip } from '../../patterns/ResourceChip'
import { SidePanel } from '../../patterns/SidePanel'
import { formatBytes } from '../catalog-common/format'
import type { ChatApi } from './api'

const UNSUPPORTED =
  "Files for this conversation live in the engine's sandbox, and the engine connected to this instance doesn't expose them yet. Ask the assistant to include the content in its reply, or ask your operator about an engine upgrade."
const EMPTY =
  'No files here yet — when the assistant generates a document in this conversation, it shows up in this list.'

const downloadHref = (chatId: string, path: string) =>
  `/api/chat/sessions/${encodeURIComponent(chatId)}/files/download?path=${encodeURIComponent(path)}`

export const SessionFilesPanel = ({
  client,
  chatId,
  open,
  onOpenChange,
}: {
  client: ChatApi
  chatId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) => {
  const files = useQuery({
    queryKey: ['chat', 'files', chatId],
    queryFn: () => client.files(chatId),
    enabled: open,
  })
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="Session files"
      closeLabel="Close session files"
      bar={{
        icons: (
          <IconButton
            variant="invisible"
            size="icon"
            label="Refresh session files"
            onClick={() => void files.refetch()}
          >
            <RefreshCwIcon aria-hidden size={16} />
          </IconButton>
        ),
      }}
    >
      {files.isPending ? (
        <StateView state="loading" message="Loading session files…" />
      ) : files.isError ? (
        <StateView state="failed" message="The session files could not be listed." />
      ) : !files.data.supported ? (
        <StateView state="blocked" message={UNSUPPORTED} />
      ) : files.data.files.length === 0 ? (
        <StateView state="empty" message={EMPTY} />
      ) : (
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
          {files.data.truncated && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Showing the most recent files only.
            </p>
          )}
          {files.data.files.map((file) => (
            <ResourceChip
              key={file.path}
              kind="data"
              glyph="doc"
              name={file.name}
              title={[file.path, formatBytes(file.size_bytes)].filter(Boolean).join(' · ')}
              href={downloadHref(chatId, file.path)}
              download
              neutral
            />
          ))}
        </div>
      )}
    </SidePanel>
  )
}
