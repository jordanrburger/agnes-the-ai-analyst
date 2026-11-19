import { Button } from '@keboola/design'
import { Copy } from '@keboola/design/icons'
import { memo, useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { documentLinks, type FoundDocument } from './foundDocuments'

export const DOCUMENTS_SHOWN = 5

const extension = (name: string) => /\.([a-z0-9]{2,4})$/i.exec(name)?.[1]?.toUpperCase() ?? 'FILE'

const KINDS: Readonly<Record<string, string>> = {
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
    <section className="chat-documents" aria-label={`${documents.length} documents`}>
      <header className="chat-documents__head">
        <span className="chat-documents__count">
          {pluralize(documents.length, 'matching file', 'matching files')}
          {linked < documents.length && (
            <span className="chat-documents__hint">
              {' · '}
              {pluralize(documents.length - linked, 'file has', 'files have')} no link
            </span>
          )}
        </span>
        {linked > 0 && (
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
        )}
      </header>
      <ul className="chat-documents__list">
        {shown.map((document) => (
          <li key={document.key} className="chat-documents__row">
            <span
              className="chat-documents__type"
              data-kind={KINDS[extension(document.name)]}
              aria-hidden
            >
              {extension(document.name)}
            </span>
            <span className="chat-documents__body">
              <span className="chat-documents__name">
                {document.url ? (
                  <AppLink href={document.url} external externalMark={false}>
                    {document.name}
                  </AppLink>
                ) : (
                  document.name
                )}
                {document.nameOnly && (
                  <span className="chat-documents__hint">Matched by name only</span>
                )}
              </span>
              {document.snippet && (
                <span className="chat-documents__snippet">{document.snippet}</span>
              )}
            </span>
            {document.url && (
              <Button
                variant="invisible"
                size="icon-xs"
                className="chat-documents__copy"
                aria-label={`Copy link to ${document.name}`}
                onClick={() => void copyText(document.url ?? '', { copied: 'Link copied' })}
              >
                <Copy aria-hidden />
              </Button>
            )}
          </li>
        ))}
      </ul>
      {documents.length > DOCUMENTS_SHOWN && (
        <div className="chat-documents__more">
          <Button
            variant="invisible"
            size="small"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? 'Show fewer' : `Show ${documents.length - DOCUMENTS_SHOWN} more`}
          </Button>
        </div>
      )}
    </section>
  )
})
