import { ListRow } from '../../patterns/ListRow'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import type { SessionFile } from './api'
import { FileThumb } from './FileThumb'
import { downloadFile, fileDetail, isPublishable, saveStamp } from './sessionFiles'
import type { SaveState } from './useLibrarySaves'

export const ConversationFileRow = ({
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
      mark={
        <FileThumb
          key={`${chatId}:${file.path}:${saveStamp(file)}`}
          chatIds={[chatId]}
          path={file.path}
          name={file.name}
          version={saveStamp(file)}
        />
      }
      actionReveal="hover"
      note={
        saved ? (
          <span role="status">
            {saved.status === 'saved' ? 'Saved to Library' : 'Saving to Library…'}
          </span>
        ) : undefined
      }
      onClick={onPreview}
      action={
        <OverflowMenu variant="invisible" label={`More actions for ${file.name}`} items={items} />
      }
    />
  )
}
