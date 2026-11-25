import { Button, Tooltip } from '@keboola/design'
import { Copy, FileSearch } from '@keboola/design/icons'
import { memo, useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { ChatCaption, ChatThingList, type ChatThingTone } from '../../patterns/ChatBlocks'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { documentLinks, type FoundDocument } from './foundDocuments'

export const DOCUMENTS_SHOWN = 5

const extension = (name: string) => /\.([a-z0-9]{2,4})$/i.exec(name)?.[1]?.toUpperCase() ?? 'FILE'

const KINDS: Readonly<Record<string, ChatThingTone>> = {
  DOC: 'doc',
  DOCX: 'doc',
  PDF: 'pdf',
  PPT: 'slides',
  PPTX: 'slides',
  KEY: 'slides',
  XLS: 'sheet',
  XLSX: 'sheet',
  CSV: 'sheet',
}

export const DocumentResults = memo(function DocumentResults({
  documents,
}: {
  documents: readonly FoundDocument[]
}) {
  const [open, setOpen] = useState(false)
  const shown = open ? documents : documents.slice(0, DOCUMENTS_SHOWN)
  const linked = documents.filter((document) => document.url).length
  return (
    <ChatThingList
      label={pluralize(documents.length, 'document', 'documents')}
      caption={
        <ChatCaption
          icon={<FileSearch />}
          title={pluralize(documents.length, 'file', 'files')}
          meta={
            linked === 0
              ? 'No links'
              : linked < documents.length
                ? pluralize(linked, 'with a link', 'with links')
                : undefined
          }
          actions={
            linked > 0 && (
              <Button
                variant="invisible"
                size="small"
                onClick={() =>
                  void copyText(documentLinks(documents), {
                    copied: `${pluralize(linked, 'link', 'links')} copied`,
                  })
                }
              >
                <Copy aria-hidden size={13} />
                {pluralWord(linked, 'Copy link', `Copy ${linked} links`)}
              </Button>
            )
          }
        />
      }
      items={shown.map((document) => ({
        key: document.key,
        kind: extension(document.name),
        tone: KINDS[extension(document.name)],
        name: document.url ? (
          <AppLink href={document.url} external externalMark={false}>
            {document.name}
          </AppLink>
        ) : (
          document.name
        ),
        hint:
          [
            linked > 0 && !document.url ? 'No link' : '',
            document.nameOnly ? 'Matched by name only' : '',
          ]
            .filter(Boolean)
            .join(' · ') || undefined,
        snippet: document.snippet || undefined,
        hoverActions: document.url ? (
          <Tooltip tooltip="Copy link" placement="top" triggerAsChild>
            <Button
              variant="invisible"
              size="icon-xs"
              aria-label={`Copy link to ${document.name}`}
              onClick={() => void copyText(document.url ?? '', { copied: 'Link copied' })}
            >
              <Copy aria-hidden />
            </Button>
          </Tooltip>
        ) : undefined,
      }))}
      footer={
        documents.length > DOCUMENTS_SHOWN && (
          <Button
            variant="invisible"
            size="small"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? 'Show fewer' : `Show ${documents.length - DOCUMENTS_SHOWN} more`}
          </Button>
        )
      }
    />
  )
})
