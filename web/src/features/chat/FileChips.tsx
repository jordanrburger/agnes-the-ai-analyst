import { Button, Link, Tooltip } from '@keboola/design'
import { BookmarkPlus, Download, LibraryBig } from '@keboola/design/icons'
import { ChatFileCards } from '../../patterns'
import { formatBytes } from '../catalog-common/format'
import type { SessionFile } from './api'
import { downloadFile, type FileRef, withoutHelperScripts } from './sessionFiles'
import type { LibrarySaves } from './useLibrarySaves'

export interface FileChipsContext {
  chatId: string
  saves: LibrarySaves
  onPreview: (file: FileRef) => void
  delivered: Readonly<Record<string, SessionFile[]>>
}

export const chipFilesOf = (
  stored: readonly FileRef[] | undefined,
  live: readonly FileRef[] | undefined,
): FileRef[] => {
  const merged = [...(stored ?? [])]
  for (const file of live ?? []) {
    if (!merged.some((m) => m.path === file.path)) merged.push(file)
  }
  return withoutHelperScripts(merged)
}

const kindOf = (name: string) => {
  const ext = /\.([a-z0-9]{1,5})$/i.exec(name)?.[1]
  return ext ? ext.toUpperCase() : 'FILE'
}

export const FileChips = ({
  files,
  context,
}: {
  files: readonly FileRef[]
  context: FileChipsContext
}) => (
  <ChatFileCards
    items={files.map((file) => {
      const saved = context.saves.stateOf(file)
      return {
        id: file.path,
        name: file.name,
        kind: kindOf(file.name),
        meta: formatBytes(file.size_bytes) ?? undefined,
        onOpen: () => context.onPreview(file),
        actions: (
          <>
            <Tooltip tooltip="Download" placement="top" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label={`Download ${file.name}`}
                onClick={() => downloadFile(context.chatId, file)}
              >
                <Download aria-hidden />
              </Button>
            </Tooltip>
            {saved?.status === 'saved' ? (
              <Tooltip tooltip="In Library" placement="top" triggerAsChild>
                <Button variant="invisible" size="icon-xs" asChild>
                  <Link href={saved.url} aria-label={`${file.name} in Library`}>
                    <LibraryBig aria-hidden />
                  </Link>
                </Button>
              </Tooltip>
            ) : (
              <Tooltip
                tooltip={saved?.status === 'saving' ? 'Saving…' : 'Save to Library'}
                placement="top"
                triggerAsChild
              >
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label={`Save ${file.name} to Library`}
                  disabled={saved?.status === 'saving'}
                  onClick={() => context.saves.save(file, 'chip')}
                >
                  <BookmarkPlus aria-hidden />
                </Button>
              </Tooltip>
            )}
          </>
        ),
      }
    })}
  />
)
