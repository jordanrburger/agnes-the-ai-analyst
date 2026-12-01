import { Button, Tooltip } from '@keboola/design'
import { Copy, Eye, FileSearch } from '@keboola/design/icons'
import { Fragment, memo, useState, type ReactNode } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { ChatCaption, ChatThingList, type ChatThingTone } from '../../patterns/ChatBlocks'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { copyText, copyTitledLinks } from '../../patterns/useCopy'
import { searchedInText, type DocumentSearch } from './documentSearch'
import {
  compactFolders,
  documentLinks,
  documentLinksPlain,
  matchedParts,
  weaker,
  folderLabel,
  type FoundDocument,
} from './foundDocuments'
import { retriesSearch, searchOutcomeCopy } from './searchOutcome'
import { previewId } from './documentPreview'
import { changedWhen } from './documentChange'
import { Timestamp } from '../../patterns/Timestamp'
import { previewable } from './useDocumentPane'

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

const SLIDES: ReadonlySet<string> = new Set(['PPT', 'PPTX', 'KEY', 'ODP'])

const breakable = (name: string) =>
  name.split(/(?<=[_.-])/).map((part, index) => (
    <Fragment key={index}>
      {index > 0 && <wbr />}
      {part}
    </Fragment>
  ))

const SEPARATOR = ' · '

const joined = (parts: readonly ReactNode[]) =>
  parts.map((part, index) => (
    <Fragment key={index}>
      {index > 0 && SEPARATOR}
      {part}
    </Fragment>
  ))

const pagePart = (document: FoundDocument): ReactNode => {
  if (!document.snippet || !document.page) return null
  const slide = SLIDES.has(extension(document.title))
  return (
    <span className="tw:whitespace-nowrap">
      <span aria-hidden>{`${slide ? 'slide' : 'p.'} ${document.page}`}</span>
      <span className="tw:sr-only">{`${slide ? 'slide' : 'page'} ${document.page}`}</span>
    </span>
  )
}

const changePart = (document: FoundDocument): ReactNode => {
  const when = document.modifiedAt ? changedWhen(document.modifiedAt) : ''
  const by = document.modifiedBy
  if (!when && !by) return null
  return (
    <span>
      Changed{' '}
      {when && document.modifiedAt && (
        <Timestamp value={document.modifiedAt} dateOnly label={when} focusable={false} />
      )}
      {by && (
        <>
          {when ? ' by ' : 'by '}
          <span className="tw:whitespace-nowrap">{by}</span>
        </>
      )}
    </span>
  )
}

const folderPart = (shown: string, full: string): ReactNode => {
  if (!shown) return null
  if (shown === full) return shown
  return (
    <>
      <span aria-hidden>{shown}</span>
      <span className="tw:sr-only">{full}</span>
    </>
  )
}

const metaText = (document: FoundDocument, showCollection: boolean) => {
  const page =
    document.snippet && document.page
      ? `${SLIDES.has(extension(document.title)) ? 'slide' : 'p.'} ${document.page}`
      : ''
  const when = document.modifiedAt ? changedWhen(document.modifiedAt) : ''
  const changed =
    when || document.modifiedBy
      ? ['Changed', when, document.modifiedBy ? `by ${document.modifiedBy}` : '']
          .filter(Boolean)
          .join(' ')
      : ''
  const where = [showCollection ? document.collection : '', document.folder]
    .filter(Boolean)
    .join(' › ')
  return [page, where, changed].filter(Boolean).join(' · ')
}

export const searchAgainMessage = (asked: string) => asked.trim() || 'Search my documents again.'

export const documentSearchText = (search: DocumentSearch) => {
  if (search.outcome) {
    const copy = searchOutcomeCopy(search.outcome)
    return `${copy.title}. ${copy.body}`
  }
  return documentLinks(search.documents)
}

const copyLinks = (documents: readonly FoundDocument[]) => {
  const linked = documents.filter((document) => document.url).length
  return copyTitledLinks(
    documents.flatMap((document) =>
      document.url ? [{ href: document.url, title: document.title }] : [],
    ),
    documentLinksPlain(documents),
    { copied: `${pluralize(linked, 'link', 'links')} copied` },
  )
}

const FoundList = ({
  documents,
  where,
  onAskAbout,
  detailsHref,
  showCollection = false,
  onPreview,
  previewing,
  anchor,
}: {
  documents: readonly FoundDocument[]
  where: string
  onAskAbout?: (chosen: readonly FoundDocument[]) => void
  detailsHref?: (document: FoundDocument) => string | null
  showCollection?: boolean
  onPreview?: (document: FoundDocument, anchor: string) => void
  previewing: string | null
  anchor: string
}) => {
  const [open, setOpen] = useState(false)
  const [openWeak, setOpenWeak] = useState(false)
  const [selecting, setSelecting] = useState(false)
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const strong = documents.filter((document) => !weaker(document))
  const weak = documents.filter(weaker)
  const split = strong.length > 0 && weak.length > 0
  const main = split ? strong : documents
  const folders = compactFolders(documents)
  const collections = new Set(documents.map((document) => document.collectionId)).size
  const withCollection = showCollection && collections > 1
  const shown = [
    ...(open || selecting ? main : main.slice(0, DOCUMENTS_SHOWN)),
    ...(split && (openWeak || selecting) ? weak : []),
  ]
  const offered = split && !openWeak && !selecting ? main : documents
  const linked = offered.filter((document) => document.url)
  const chosen = documents.filter((document) => picked.has(document.key))
  const chosenLinked = chosen.filter((document) => document.url)
  const canPreview = (document: FoundDocument) => Boolean(onPreview) && previewable(document)
  const isPreviewing = (document: FoundDocument) => previewing === previewId(anchor, document)
  const stopSelecting = () => {
    setSelecting(false)
    setPicked(new Set())
  }
  const toggle = (key: string, checked: boolean) =>
    setPicked((current) => {
      const next = new Set(current)
      if (checked) next.add(key)
      else next.delete(key)
      return next
    })
  const meta = [
    linked.length === 0
      ? ''
      : linked.length < offered.length
        ? pluralize(linked.length, 'with a link', 'with links')
        : '',
    where,
  ]
    .filter(Boolean)
    .join(' · ')
  const actions = selecting ? (
    <>
      <Button variant="invisible" size="small" onClick={stopSelecting}>
        Cancel
      </Button>
      {linked.length > 0 && (
        <Button
          variant="invisible"
          size="small"
          disabled={chosenLinked.length === 0}
          disabledReason={chosenLinked.length === 0 ? 'Pick at least one file' : undefined}
          onClick={() => void copyLinks(chosenLinked)}
        >
          <Copy aria-hidden size={13} />
          {chosenLinked.length === 0
            ? 'Copy links'
            : pluralWord(chosenLinked.length, 'Copy link', `Copy ${chosenLinked.length} links`)}
        </Button>
      )}
      {onAskAbout && (
        <Button
          variant="secondary"
          size="small"
          disabled={chosen.length === 0}
          disabledReason={chosen.length === 0 ? 'Pick at least one file' : undefined}
          onClick={() => {
            onAskAbout(chosen)
            stopSelecting()
          }}
        >
          Ask about these
        </Button>
      )}
    </>
  ) : (
    <>
      {onAskAbout && documents.length === 1 && documents[0] ? (
        <Button
          variant="invisible"
          size="small"
          onClick={() => documents[0] && onAskAbout([documents[0]])}
        >
          Ask about it
        </Button>
      ) : (
        (onAskAbout ? documents.length > 1 : linked.length > 1) && (
          <Button variant="invisible" size="small" onClick={() => setSelecting(true)}>
            Choose files
          </Button>
        )
      )}
      {linked.length > 0 && (
        <Button variant="invisible" size="small" onClick={() => void copyLinks(linked)}>
          <Copy aria-hidden size={13} />
          {pluralWord(linked.length, 'Copy link', `Copy ${linked.length} links`)}
        </Button>
      )}
    </>
  )
  return (
    <ChatThingList
      variant="documents"
      label={pluralize(documents.length, 'document', 'documents')}
      caption={
        <ChatCaption
          icon={<FileSearch />}
          title={
            selecting
              ? chosen.length === 0
                ? `Choose from ${pluralize(documents.length, 'file', 'files')}`
                : `${chosen.length} selected`
              : `Found ${pluralize(main.length, 'file', 'files')}`
          }
          meta={selecting ? undefined : meta || undefined}
          actions={actions}
        />
      }
      items={shown.map((document) => ({
        key: document.key,
        kind: extension(document.title),
        tone: KINDS[extension(document.title)],
        select:
          selecting && (document.url || onAskAbout)
            ? {
                checked: picked.has(document.key),
                onChange: (checked: boolean) => toggle(document.key, checked),
                label: `Select ${document.title}`,
              }
            : undefined,
        name: (() => {
          const href = selecting ? null : (document.url ?? detailsHref?.(document) ?? null)
          if (!href) return <span>{breakable(document.title)}</span>
          return document.url ? (
            <AppLink href={href} external>
              {breakable(document.title)}
            </AppLink>
          ) : (
            <AppLink href={href}>{breakable(document.title)}</AppLink>
          )
        })(),
        hint:
          [
            linked.length > 0 && !document.url ? 'No link' : '',
            document.nameOnly ? 'Matched by name only' : '',
            split && document.partial ? 'Has only some of your words' : '',
          ]
            .filter(Boolean)
            .join(' · ') || undefined,
        meta: (() => {
          const where =
            withCollection && document.collection ? (
              <span>
                {document.collectionSlug && !selecting ? (
                  <AppLink href={`/library/${encodeURIComponent(document.collectionSlug)}`}>
                    {document.collection}
                  </AppLink>
                ) : (
                  document.collection
                )}
                {folders.get(document.key) ? ' › ' : ''}
                {folderPart(folders.get(document.key) ?? '', document.folder)}
              </span>
            ) : (
              folderPart(folders.get(document.key) ?? '', document.folder)
            )
          const parts = [pagePart(document), where, changePart(document)].filter(Boolean)
          return parts.length > 0 ? (
            <span title={metaText(document, showCollection)}>{joined(parts)}</span>
          ) : undefined
        })(),
        snippet: document.snippet
          ? matchedParts(document.snippet, document.terms).map((part, index) =>
              part.match ? (
                <mark key={index} className="chat-things__match">
                  {part.text}
                </mark>
              ) : (
                <Fragment key={index}>{part.text}</Fragment>
              ),
            )
          : undefined,
        onOpen: canPreview(document) ? () => onPreview?.(document, anchor) : undefined,
        current: !selecting && isPreviewing(document),
        hoverActions:
          selecting || (!canPreview(document) && !document.url) ? undefined : (
            <>
              {canPreview(document) && (
                <Tooltip tooltip="Preview" placement="top" triggerAsChild>
                  <Button
                    variant="invisible"
                    size="icon-xs"
                    aria-label={`Preview ${document.title}`}
                    aria-pressed={isPreviewing(document)}
                    onClick={() => onPreview?.(document, anchor)}
                  >
                    <Eye aria-hidden />
                  </Button>
                </Tooltip>
              )}
              {document.url && (
                <Tooltip tooltip="Copy link" placement="top" triggerAsChild>
                  <Button
                    variant="invisible"
                    size="icon-xs"
                    aria-label={`Copy link to ${document.title}`}
                    onClick={() => void copyText(document.url ?? '', { copied: 'Link copied' })}
                  >
                    <Copy aria-hidden />
                  </Button>
                </Tooltip>
              )}
            </>
          ),
      }))}
      footer={
        !selecting &&
        (main.length > DOCUMENTS_SHOWN || split) && (
          <>
            {main.length > DOCUMENTS_SHOWN && (
              <Button
                variant="invisible"
                size="small"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
              >
                {open ? 'Show fewer' : `Show ${main.length - DOCUMENTS_SHOWN} more`}
              </Button>
            )}
            {split && (
              <Button
                variant="invisible"
                size="small"
                aria-expanded={openWeak}
                onClick={() => setOpenWeak((o) => !o)}
              >
                {openWeak
                  ? pluralWord(weak.length, 'Hide weaker match', 'Hide weaker matches')
                  : `Show ${pluralize(weak.length, 'weaker match', 'weaker matches')}`}
              </Button>
            )}
          </>
        )
      }
    />
  )
}

export const DocumentResults = memo(function DocumentResults({
  search,
  onRetry,
  onAskAbout,
  detailsHref,
  retryDisabledReason,
  showCollection,
  onPreview,
  previewing = null,
  anchor = '',
}: {
  search: DocumentSearch
  onRetry?: () => void
  onAskAbout?: (chosen: readonly FoundDocument[]) => void
  detailsHref?: (document: FoundDocument) => string | null
  retryDisabledReason?: string
  showCollection?: boolean
  onPreview?: (document: FoundDocument, anchor: string) => void
  previewing?: string | null
  anchor?: string
}) {
  const where = search.searchedIn
    ? searchedInText(search.searchedIn)
    : search.tried
      ? `Tried ${folderLabel(search.tried)}`
      : ''
  if (!search.outcome)
    return (
      <FoundList
        documents={search.documents}
        where={where}
        onAskAbout={onAskAbout}
        detailsHref={detailsHref}
        showCollection={showCollection}
        onPreview={onPreview}
        previewing={previewing}
        anchor={anchor}
      />
    )
  const copy = searchOutcomeCopy(search.outcome)
  const retry = onRetry && retriesSearch(search.outcome)
  return (
    <ChatThingList
      variant="documents"
      label="Document search"
      tone={copy.tone === 'warn' ? 'warn' : undefined}
      caption={
        <ChatCaption
          icon={<FileSearch />}
          tone={copy.tone === 'warn' ? 'warn' : undefined}
          title={copy.title}
          meta={where || undefined}
        />
      }
      status={
        <>
          <p>{copy.body}</p>
          {retry && (
            <Button
              variant="secondary"
              size="small"
              disabled={retryDisabledReason !== undefined}
              disabledReason={retryDisabledReason}
              onClick={onRetry}
            >
              Search again
            </Button>
          )}
        </>
      }
      items={[]}
    />
  )
})
