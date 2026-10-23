import { DownloadIcon } from '@keboola/design/icons'
import { IconButton } from '../../patterns/IconButton'
import { ListRow } from '../../patterns/ListRow'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import type { SessionFile } from './api'
import { downloadFile, fileDetail, isPublishable } from './sessionFiles'
import type { SaveState } from './useLibrarySaves'

export const SessionFileRow = ({
  chatId,
  file,
  saved,
  onPreview,
  onSave,
  onPublish,
}: {
  chatId: string
  file: SessionFile
  saved: SaveState | undefined
  onPreview: () => void
  onSave: () => void
  onPublish: () => void
}) => {
  const items: OverflowMenuItem[] = [
    { label: 'Preview', onSelect: onPreview, keepFocus: true },
    { label: 'Download', onSelect: () => downloadFile(chatId, file) },
    saved?.status === 'saved'
      ? { label: 'Open in Library', href: saved.url, external: true }
      : {
          label: saved?.status === 'saving' ? 'Saving to Library…' : 'Save to Library',
          onSelect: onSave,
          disabled: saved?.status === 'saving',
        },
    ...(isPublishable(file)
      ? [{ label: 'Publish as artifact…', onSelect: onPublish, keepFocus: true }]
      : []),
  ]
  return (
    <ListRow
      title={file.name}
      tooltip={file.path}
      sub={fileDetail(file)}
      note={
        saved ? (
          <span role="status">
            {saved.status === 'saved' ? 'Saved to Library' : 'Saving to Library…'}
          </span>
        ) : undefined
      }
      onClick={onPreview}
      action={
        <>
          <IconButton
            variant="invisible"
            size="icon"
            label={`Download ${file.name}`}
            onClick={() => downloadFile(chatId, file)}
          >
            <DownloadIcon aria-hidden size={16} />
          </IconButton>
          <OverflowMenu variant="invisible" label={`More actions for ${file.name}`} items={items} />
        </>
      }
    />
  )
}
