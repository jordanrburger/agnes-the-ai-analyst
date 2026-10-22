import { RefreshCwIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { ResourceChip } from '../../patterns/ResourceChip'
import { SidePanel } from '../../patterns/SidePanel'
import { formatBytes } from '../catalog-common/format'
import type { ChatApi } from './api'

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
      ) : files.data.length === 0 ? (
        <StateView state="empty" message="No files in this conversation yet." />
      ) : (
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
          {files.data.map((file) => (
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
