import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, Modal, Tooltip } from '@keboola/design'
import { Info, Maximize2, X } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import type { MouseEvent, ReactNode } from 'react'
import { FitGuide, IndexBody, matchesAllTerms, SidePanel, StateView } from '../../patterns'
import { AgentPrompt } from './AgentPrompt'
import { KEYS, type FiltersApi } from './api'
import { T } from './styles'

export const CONTENT_SYSTEM_PROMPT =
  'Create an Agnes content system, either a document type for <kind of document> or a writing style for <language and audience>, read by <reader>. Follow the artifact-content-systems skill from the artifact-publisher plugin, model a document type on agnes/design-proposal or a writing style on agnes/plain-language, validate it with agnes content-system check, and publish it to the Store with agnes content-system publish.'

export interface ContentSystemRow {
  ref: string
  kind: string
  content_kind: string
  title: string
  purpose: string
  when_to_use?: string | null
  publisher: string
  sections?: { id: string; title: string; presence: string }[]
}

interface ContentSystemPayload {
  when_not_to_use?: string
  languages?: string[]
  sentence?: { max_words_in_lists?: number; max_words_in_paragraphs?: number }
  paragraph?: { max_sentences?: number }
}

export function matchesContentSystem(row: ContentSystemRow, q: string | undefined): boolean {
  if (!q) return true
  return matchesAllTerms([row.title, row.purpose, row.when_to_use ?? '', row.publisher], q)
}

export function contentSystemKey(row: ContentSystemRow): string {
  const slug = row.kind === 'starter' ? row.ref.split('/', 2)[1]?.split('@', 1)[0] : undefined
  return slug ?? row.ref.split('@', 1)[0] ?? row.ref
}

export function contentSystemSel(row: ContentSystemRow): string {
  return `content:${contentSystemKey(row)}`
}

export function contentSystemHref(row: ContentSystemRow): string {
  return `/artifacts/content-systems/${row.kind === 'starter' ? contentSystemKey(row) : row.ref}`
}

export const isStyle = (row: ContentSystemRow) => row.content_kind === 'style'

export function contentSystemChatPrompt(row: ContentSystemRow): string {
  return isStyle(row)
    ? `Write it in the ${row.title} writing style (Agnes content system ${row.ref}).`
    : `Write it as a ${row.title}, following the Agnes content system ${row.ref}.`
}

function plainClick(event: MouseEvent<HTMLElement>): boolean {
  return !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)
}

export function ContentSystemCard({
  row,
  selected,
  onSelect,
}: {
  row: ContentSystemRow
  selected: boolean
  onSelect: () => void
}) {
  const sections = row.sections?.length ?? 0
  return (
    <div className="tw:flex tw:h-full tw:flex-col tw:gap-2">
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <h3 className="tw:text-base tw:font-semibold" style={{ margin: 0 }}>
          <AppLink
            href={contentSystemHref(row)}
            aria-current={selected ? 'true' : undefined}
            data-row-title={contentSystemSel(row)}
            data-card-title=""
            onClick={(event) => {
              if (!plainClick(event)) return
              event.preventDefault()
              onSelect()
            }}
            className="tw:rounded tw:text-foreground tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring/50"
            style={{ textDecoration: 'none' }}
          >
            {row.title}
          </AppLink>
        </h3>
        {row.kind !== 'starter' && <Badge color="gray-inverse">From the Store</Badge>}
      </div>
      <p
        className="tw:text-sm"
        style={{
          color: T.textSecondary,
          margin: 0,
          display: '-webkit-box',
          WebkitLineClamp: 3,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}
      >
        {row.when_to_use || row.purpose}
      </p>
      <span className="tw:mt-auto tw:text-xs" style={{ color: T.textMuted }}>
        {isStyle(row)
          ? row.kind === 'starter'
            ? 'Writing style · built in'
            : `Writing style · ${row.publisher}`
          : [
              sections > 0 ? `${sections} sections` : null,
              row.kind === 'starter' ? 'worked example' : row.publisher,
            ]
              .filter(Boolean)
              .join(' · ')}
      </span>
    </div>
  )
}

export function ContentSystemsList({
  rows,
  state,
  searching,
  selectedKey,
  onSelect,
  onAdd,
  onClearSearch,
}: {
  rows: ContentSystemRow[]
  state: 'loading' | 'failed' | 'ready'
  searching: boolean
  selectedKey: string | undefined
  onSelect: (row: ContentSystemRow) => void
  onAdd: () => void
  onClearSearch: () => void
}) {
  if (state === 'loading') return <StateView state="loading" message="Loading content systems…" />
  if (state === 'failed')
    return <StateView state="failed" message="The content systems could not be loaded." />
  if (rows.length === 0)
    return searching ? (
      <StateView
        state="nothing_found"
        message="No content system matches this search."
        action={
          <Button type="button" variant="secondary" size="small" onClick={onClearSearch}>
            Clear search
          </Button>
        }
      />
    ) : (
      <StateView
        state="empty"
        message="No content systems are available yet."
        action={
          <Button type="button" variant="primary" size="small" onClick={onAdd}>
            Add content system
          </Button>
        }
      />
    )
  return (
    <IndexBody<ContentSystemRow>
      view="cards"
      columns={[]}
      rows={rows}
      rowKey={contentSystemKey}
      state="ready"
      messages={{ loading: 'Loading content systems…', empty: null }}
      selectedKey={selectedKey ?? null}
      onRowActivate={onSelect}
      card={(row) => (
        <ContentSystemCard
          row={row}
          selected={selectedKey === contentSystemKey(row)}
          onSelect={() => onSelect(row)}
        />
      )}
      groups={[
        {
          key: 'structure',
          label: 'Document types',
          rows: rows.filter((r) => !isStyle(r)),
        },
        { key: 'style', label: 'Writing styles', rows: rows.filter(isStyle) },
      ].filter((group) => group.rows.length > 0)}
    />
  )
}

function styleLimits(payload: ContentSystemPayload): string[] {
  const out: string[] = []
  const inParagraphs = payload.sentence?.max_words_in_paragraphs
  const inLists = payload.sentence?.max_words_in_lists
  const sentences = payload.paragraph?.max_sentences
  if (inParagraphs) out.push(`Up to ${inParagraphs} words a sentence in paragraphs`)
  if (inLists) out.push(`Up to ${inLists} words a sentence in lists`)
  if (sentences) out.push(`Up to ${sentences} sentences a paragraph`)
  return out
}

function languageName(code: string): string {
  try {
    return new Intl.DisplayNames(['en'], { type: 'language' }).of(code) ?? code
  } catch {
    return code
  }
}

export function withLinks(
  text: string,
  rows: ContentSystemRow[],
  onSelect: (row: ContentSystemRow) => void,
): ReactNode {
  const byKey = new Map(
    rows.filter((r) => r.kind === 'starter').map((r) => [contentSystemKey(r), r]),
  )
  const pattern = /\b(?:agnes\/)?([a-z][a-z0-9]*(?:-[a-z0-9]+)+)(?:@\d+)?\b/g
  const parts: ReactNode[] = []
  let last = 0
  for (const match of text.matchAll(pattern)) {
    const target = byKey.get(match[1] ?? '')
    if (!target) continue
    parts.push(text.slice(last, match.index))
    parts.push(
      <AppLink
        key={match.index}
        href={`/artifacts?view=systems&sel=${encodeURIComponent(contentSystemSel(target))}`}
        onClick={(event) => {
          if (!plainClick(event)) return
          event.preventDefault()
          onSelect(target)
        }}
        style={{ color: T.link }}
      >
        {target.title}
      </AppLink>,
    )
    last = match.index + match[0].length
  }
  parts.push(text.slice(last))
  return parts.length === 1 ? text : <>{parts}</>
}

export function ContentSystemDetails({
  row,
  known,
  api,
  inSheet,
  onClose,
  onSelect,
  onUse,
}: {
  row: ContentSystemRow
  known: ContentSystemRow[]
  api: FiltersApi
  inSheet: boolean
  onClose: () => void
  onSelect: (row: ContentSystemRow) => void
  onUse: (row: ContentSystemRow) => void
}) {
  const detail = useQuery({
    queryKey: KEYS.contentSystem(row.ref),
    queryFn: () => api.contentSystem(row.ref),
    staleTime: 5 * 60_000,
  })
  const payload = (detail.data?.payload ?? {}) as ContentSystemPayload
  const style = isStyle(row)
  const guideLabel = style ? 'Open the full guide' : 'Open the full guide and example'
  const limits = styleLimits(payload)
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:items-center tw:justify-between tw:gap-1">
          <span className="tw:text-xs tw:font-medium" style={{ color: T.textMuted }}>
            {inSheet ? null : style ? 'Writing style' : 'Document type'}
          </span>
          <span className="tw:flex tw:items-center tw:gap-1">
            <Tooltip tooltip={guideLabel} triggerAsChild>
              <Button asChild variant="invisible" size="small">
                <AppLink href={contentSystemHref(row)} aria-label={guideLabel}>
                  <Maximize2 aria-hidden size={16} />
                </AppLink>
              </Button>
            </Tooltip>
            {!inSheet && (
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label="Close details"
                onClick={onClose}
              >
                <X aria-hidden size={16} />
              </Button>
            )}
          </span>
        </div>
        <h2 className="tw:text-xl tw:font-semibold" style={{ color: T.text, margin: 0 }}>
          {row.title}
        </h2>
        <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0, lineHeight: 1.5 }}>
          {row.purpose}
        </p>
      </div>
      <section className="tw:flex tw:flex-col tw:gap-3" aria-label="Use it">
        <AgentPrompt prompt={contentSystemChatPrompt(row)} />
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
          <Button type="button" variant="secondary" size="small" onClick={() => onUse(row)}>
            Use in new artifact
          </Button>
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            Records it on the artifact. It doesn&apos;t rewrite what you upload.
          </span>
        </span>
      </section>
      {detail.isPending ? (
        <StateView state="loading" message="Loading details…" />
      ) : (
        <FitGuide
          labelAs="h3"
          fits={row.when_to_use ? [withLinks(row.when_to_use, known, onSelect)] : []}
          misfits={
            payload.when_not_to_use ? [withLinks(payload.when_not_to_use, known, onSelect)] : []
          }
        />
      )}
      {detail.isError && (
        <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
          Some details could not be loaded. The full guide has all of them.
        </p>
      )}
      {!style && (row.sections?.length ?? 0) > 0 && (
        <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Outline">
          <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            Outline
          </h3>
          <ol
            className="tw:flex tw:list-decimal tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm"
            style={{ color: T.textSecondary, margin: 0 }}
          >
            {row.sections?.map((section) => (
              <li
                key={section.id}
                style={section.presence === 'required' ? undefined : { color: T.textMuted }}
              >
                {section.title}
                {section.presence !== 'required' && ' (when it applies)'}
              </li>
            ))}
          </ol>
        </section>
      )}
      {style && (limits.length > 0 || (payload.languages?.length ?? 0) > 0) && (
        <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Limits">
          <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            Limits
          </h3>
          <ul
            className="tw:flex tw:list-disc tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm"
            style={{ color: T.textSecondary, margin: 0 }}
          >
            {limits.map((limit) => (
              <li key={limit}>{limit}</li>
            ))}
            {(payload.languages?.length ?? 0) > 0 && (
              <li>Written for {payload.languages?.map(languageName).join(', ')}</li>
            )}
          </ul>
        </section>
      )}
      <AppLink href={contentSystemHref(row)} className="tw:text-sm" style={{ color: T.link }}>
        {guideLabel}
      </AppLink>
    </div>
  )
}

const LAYERS = [
  {
    title: 'Document type',
    text: 'How the document is composed: its sections, their order and what each one answers.',
    example: 'Data report: frame, results, interpretation, limitations, method.',
  },
  {
    title: 'Writing style',
    text: 'How its sentences read: length limits, rules and words to avoid.',
    example: 'Plain language: everyday words, up to 25 words a sentence.',
  },
  {
    title: 'Design system',
    href: '/artifacts?view=systems',
    text: 'How it looks: colours, fonts and components.',
    example: 'Executive report: navy and gold, serif headings.',
  },
]

export function SystemsExplainerButton() {
  const label = 'How documents are put together'
  return (
    <Modal>
      <Tooltip tooltip={label} triggerAsChild>
        <Modal.Trigger asChild>
          <Button type="button" variant="invisible" size="icon-xs" aria-label={label}>
            <Info aria-hidden size={18} />
          </Button>
        </Modal.Trigger>
      </Tooltip>
      <Modal.Content size="medium">
        <Modal.Header description="Every artifact can combine three independent choices. Pick any, all or none.">
          {label}
        </Modal.Header>
        <Modal.Body>
          <div className="tw:flex tw:flex-col tw:gap-3">
            {LAYERS.map((layer) => (
              <section
                key={layer.title}
                className="tw:flex tw:flex-col tw:gap-1 tw:rounded-xl tw:p-4"
                style={{ background: T.surfaceDim }}
              >
                <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
                  {'href' in layer && layer.href ? (
                    <AppLink href={layer.href} style={{ color: T.link }}>
                      {layer.title}
                    </AppLink>
                  ) : (
                    layer.title
                  )}
                </h3>
                <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
                  {layer.text}
                </p>
                <p className="tw:text-xs" style={{ color: T.textMuted, margin: 0 }}>
                  {layer.example}
                </p>
              </section>
            ))}
            <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
              When they disagree on wording, the writing style wins. It never removes a section or
              changes a fact, and the design system only changes the look.
            </p>
            <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
              Open a card to see its outline or limits and a prompt to give your agent.
            </p>
          </div>
        </Modal.Body>
      </Modal.Content>
    </Modal>
  )
}

const ADD_STEPS = [
  <>
    Decide whether it is a document type (outline, method, checklist) or a writing style (sentence
    limits, rules, words to avoid), and who reads the result.
  </>,
  <>
    The agent drafts it, following the <code>artifact-content-systems</code> skill from the
    artifact-publisher plugin.
  </>,
  <>
    Check it with <code>agnes content-system check</code> against a sample draft.
  </>,
  <>
    Publish it to the Store with{' '}
    <code>agnes content-system publish --payload content-system.json</code>.
  </>,
]

export function AddContentSystemPanel({
  open,
  onOpenChange,
  instanceName,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  instanceName: string
}) {
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="Add content system"
      subtitle={`Write a content system with an AI agent: Claude Code, Codex or the ${instanceName} chat. A document type fixes the structure; a writing style shapes the sentences.`}
      footer={
        <span className="tw:flex tw:justify-end">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </span>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <AgentPrompt prompt={CONTENT_SYSTEM_PROMPT} />
        <div className="tw:flex tw:flex-col tw:gap-2" style={{ paddingTop: 8 }}>
          <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            How it works
          </h3>
          <ol
            className="tw:flex tw:list-decimal tw:flex-col tw:gap-2 tw:pl-5 tw:text-sm"
            style={{ color: T.textSecondary, margin: 0 }}
          >
            {ADD_STEPS.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </div>
      </div>
    </SidePanel>
  )
}
