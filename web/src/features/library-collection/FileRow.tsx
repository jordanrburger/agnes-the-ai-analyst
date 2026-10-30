import { Button } from '@keboola/design'
import { Download, FileText, Image, Sheet, Trash2 } from '@keboola/design/icons'
import type { MouseEvent } from 'react'
import { AppLink, IconButton, ListRow, StatusMark } from '../../patterns'
import type { CollectionFile } from './types'
import { fileKind, fileMeta, statusTone, statusWord } from './words'

const KIND_ICON = { table: Sheet, image: Image, doc: FileText } as const

export interface FileRowProps {
  file: CollectionFile
  slug: string
  canDelete: boolean
  canReingest: boolean
  busy: boolean
  folderHref: (path: string) => string
  onPreview: (file: CollectionFile) => void
  onReingest: (file: CollectionFile) => void
  onDelete: (file: CollectionFile) => void
}

const opensInPlace = (event: MouseEvent<HTMLAnchorElement>) =>
  event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey

export const FileRow = ({
  file,
  slug,
  canDelete,
  canReingest,
  busy,
  folderHref,
  onPreview,
  onReingest,
  onDelete,
}: FileRowProps) => {
  const Icon = KIND_ICON[fileKind(file.file_type)]
  const href = `/library/${encodeURIComponent(slug)}/f/${encodeURIComponent(file.id)}`
  const segments = file.path_segments ?? []
  return (
    <ListRow
      interactive={false}
      mark={<Icon aria-hidden size={16} />}
      title={
        <AppLink
          href={href}
          onClick={(event) => {
            if (!opensInPlace(event)) return
            event.preventDefault()
            onPreview(file)
          }}
        >
          {file.filename}
        </AppLink>
      }
      sub={
        <>
          {fileMeta(file)}
          {segments.length > 0 && (
            <span className="tw:block" title={file.path ?? undefined}>
              {segments.map((segment, index) => {
                const prefix = segments.slice(0, index + 1).join('/')
                return (
                  <span key={prefix}>
                    {index > 0 && <span aria-hidden="true"> / </span>}
                    <AppLink href={folderHref(prefix)} title={`Show everything in ${prefix}`}>
                      {segment}
                    </AppLink>
                  </span>
                )
              })}
            </span>
          )}
        </>
      }
      note={file.reason ?? undefined}
      trailing={
        <>
          <StatusMark
            tone={statusTone(file.processing_status)}
            label={statusWord(file.processing_status)}
          />
          {file.download_href && (
            <IconButton label={`Download ${file.filename}`} variant="invisible" asChild>
              <AppLink href={file.download_href} download={file.filename}>
                <Download aria-hidden size={15} />
              </AppLink>
            </IconButton>
          )}
          {canReingest && (
            <Button
              type="button"
              variant="invisible"
              size="small"
              disabled={busy}
              onClick={() => onReingest(file)}
            >
              Re-ingest
            </Button>
          )}
          {canDelete && (
            <IconButton
              label={`Delete ${file.filename}`}
              variant="invisible"
              disabled={busy}
              onClick={() => onDelete(file)}
            >
              <Trash2 aria-hidden size={15} />
            </IconButton>
          )}
        </>
      }
    />
  )
}
