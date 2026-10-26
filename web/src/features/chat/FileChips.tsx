import { Button, FileDownloadChip, Link } from '@keboola/design'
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

export const FileChips = ({
  files,
  context,
}: {
  files: readonly FileRef[]
  context: FileChipsContext
}) => (
  <div className="tw:flex tw:flex-wrap tw:gap-2">
    {files.map((file) => {
      const saved = context.saves.stateOf(file)
      return (
        <FileDownloadChip
          key={file.path}
          fileName={file.name}
          filePath={file.path}
          size={formatBytes(file.size_bytes) ?? undefined}
          onDownload={() => downloadFile(context.chatId, file)}
          onPreview={() => context.onPreview(file)}
          actions={
            saved?.status === 'saved' ? (
              <Link href={saved.url}>In Library ↗</Link>
            ) : (
              <Button
                variant="invisible"
                size="small"
                disabled={saved?.status === 'saving'}
                onClick={() => context.saves.save(file, 'chip')}
              >
                {saved?.status === 'saving' ? 'Saving…' : 'Save to Library'}
              </Button>
            )
          }
        />
      )
    })}
  </div>
)
