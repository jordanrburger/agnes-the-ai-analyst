import { FileText, Image, Sheet } from '@keboola/design/icons'
import { ListRow, OverflowMenu, StatusMark, Timestamp, type OverflowMenuItem } from '../../patterns'
import type { CollectionFile } from './types'
import { fileKind, fileMeta, fileNote, folderLabel, statusTone, statusWord } from './words'

const KIND_ICON = { table: Sheet, image: Image, doc: FileText } as const

export interface FileRowProps {
  file: CollectionFile
  slug: string
  showFolder: boolean
  canDelete: boolean
  canReingest: boolean
  busy: boolean
  onPreview: (file: CollectionFile) => void
  onReingest: (file: CollectionFile) => void
  onDelete: (file: CollectionFile) => void
}

export const fileHref = (slug: string, fileId: string) =>
  `/library/${encodeURIComponent(slug)}/f/${encodeURIComponent(fileId)}`

export const FileRow = ({
  file,
  slug,
  showFolder,
  canDelete,
  canReingest,
  busy,
  onPreview,
  onReingest,
  onDelete,
}: FileRowProps) => {
  const Icon = KIND_ICON[fileKind(file.file_type)]
  const ready = file.processing_status === 'indexed'
  const archive = file.bundle_children != null || file.from_archive ? fileMeta(file) : ''
  const sub = [archive, showFolder ? folderLabel(file) : ''].filter(Boolean).join(' · ')
  const note = fileNote(file)
  const typingWarning = ready && note !== '' && note === file.typing_note
  const menu: OverflowMenuItem[] = [
    { label: 'Preview', onSelect: () => onPreview(file) },
    ...(file.download_href ? [{ label: 'Download', href: file.download_href }] : []),
    ...(canReingest
      ? [{ label: 'Re-ingest', disabled: busy, onSelect: () => onReingest(file) }]
      : []),
    ...(canDelete
      ? [{ label: 'Delete file', danger: true, disabled: busy, onSelect: () => onDelete(file) }]
      : []),
  ]
  return (
    <ListRow
      href={fileHref(slug, file.id)}
      mark={<Icon aria-hidden size={16} />}
      title={file.filename}
      sub={sub || undefined}
      note={note || undefined}
      noteMark={typingWarning ? <StatusMark tone="needs-you" bare /> : undefined}
      noteTone={
        file.processing_status === 'rejected' ? 'danger' : typingWarning ? 'warning' : undefined
      }
      clamp={1}
      meta={
        file.created_at ? (
          <Timestamp value={file.created_at} dateOnly focusable={false} />
        ) : undefined
      }
      trailing={
        ready ? undefined : (
          <StatusMark
            tone={statusTone(file.processing_status)}
            label={statusWord(file.processing_status)}
          />
        )
      }
      actionReveal="hover"
      action={<OverflowMenu variant="invisible" label={`More for ${file.filename}`} items={menu} />}
    />
  )
}
