import { Button, Tooltip } from '@keboola/design'
import { BookmarkPlus, Download, Eye, FileText, LibraryBig } from '@keboola/design/icons'
import { ChatCaption, ChatThingList, type ChatThingTone } from '../../patterns/ChatBlocks'
import { pluralize } from '../../patterns/pluralize'
import { formatBytes } from '../catalog-common/format'
import type { SessionFile } from './api'
import { downloadFile, type FileRef, withoutHelperScripts } from './sessionFiles'
import type { LibrarySaves } from './useLibrarySaves'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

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

const KINDS: Readonly<Record<string, { tone: ChatThingTone; word: string }>> = {
  DOC: { tone: 'doc', word: 'Word document' },
  DOCX: { tone: 'doc', word: 'Word document' },
  MD: { tone: 'doc', word: 'Text document' },
  TXT: { tone: 'doc', word: 'Text file' },
  PDF: { tone: 'pdf', word: 'PDF' },
  PPT: { tone: 'slides', word: 'PowerPoint' },
  PPTX: { tone: 'slides', word: 'PowerPoint' },
  XLS: { tone: 'sheet', word: 'Spreadsheet' },
  XLSX: { tone: 'sheet', word: 'Spreadsheet' },
  CSV: { tone: 'sheet', word: 'CSV table' },
  PNG: { tone: 'app', word: 'Image' },
  JPG: { tone: 'app', word: 'Image' },
  SVG: { tone: 'app', word: 'Image' },
  HTML: { tone: 'app', word: 'Web page' },
}

const metaOf = (file: FileRef) => {
  const word = KINDS[kindOf(file.name)]?.word
  const size = formatBytes(file.size_bytes)
  return [word, size].filter(Boolean).join(' · ') || undefined
}

export const FileChips = ({
  files,
  context,
}: {
  files: readonly FileRef[]
  context: FileChipsContext
}) => (
  <ChatThingList
    label={pluralize(files.length, 'file', 'files')}
    caption={
      <ChatCaption
        icon={<FileText />}
        title={pluralize(files.length, 'file', 'files')}
        meta="Made in this answer"
      />
    }
    items={files.map((file) => {
      const saved = context.saves.stateOf(file)
      return {
        key: file.path,
        kind: kindOf(file.name),
        tone: KINDS[kindOf(file.name)]?.tone,
        name: file.name,
        meta: metaOf(file),
        hoverActions: (
          <>
            <Tooltip tooltip="Preview" placement="top" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label={`Preview ${file.name}`}
                onClick={() => context.onPreview(file)}
              >
                <Eye aria-hidden />
              </Button>
            </Tooltip>
            {saved?.status === 'saved' ? (
              <Tooltip tooltip="In Library" placement="top" triggerAsChild>
                <Button variant="invisible" size="icon-xs" asChild>
                  <AppLink
                    href={saved.url}
                    external
                    externalMark={false}
                    aria-label={`${file.name} in Library`}
                    className={TEXT_LINK}
                  >
                    <LibraryBig aria-hidden />
                  </AppLink>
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
        actions: (
          <Button
            variant="secondary"
            size="small"
            aria-label={`Download ${file.name}`}
            onClick={() => downloadFile(context.chatId, file)}
          >
            <Download aria-hidden size={13} />
            Download
          </Button>
        ),
      }
    })}
  />
)
