import { Badge, Button, Card } from '@keboola/design'
import { SidePanel, StateView } from '../../patterns'
import { AgentPrompt } from './AgentPrompt'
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

export function matchesContentSystem(row: ContentSystemRow, q: string | undefined): boolean {
  if (!q) return true
  const needle = q.trim().toLowerCase()
  return [row.title, row.purpose, row.when_to_use, row.publisher].some((v) =>
    v?.toLowerCase().includes(needle),
  )
}

export function contentSystemHref(row: ContentSystemRow): string {
  const slug = row.kind === 'starter' ? row.ref.split('/', 2)[1]?.split('@', 1)[0] : undefined
  return `/artifacts/content-systems/${slug ?? row.ref}`
}

function ContentSystemCard({ row }: { row: ContentSystemRow }) {
  const structure = row.content_kind !== 'style'
  const sections = row.sections?.length ?? 0
  return (
    <Card bordered padding="medium" className="tw:flex tw:h-full tw:flex-col tw:gap-3">
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
          <h3 className="tw:text-base tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            {row.title}
          </h3>
          <span className="tw:truncate tw:text-xs" style={{ color: T.textMuted }}>
            {row.publisher}
          </span>
        </div>
        <Badge color="gray-inverse">{row.kind === 'starter' ? 'Built in' : 'Store'}</Badge>
      </div>
      <p className="tw:line-clamp-2 tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
        {row.purpose}
      </p>
      {structure && row.when_to_use && (
        <p className="tw:line-clamp-1 tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          <span style={{ color: T.text }}>When to use:</span> {row.when_to_use}
        </p>
      )}
      <div
        className="tw:mt-auto tw:flex tw:items-center tw:justify-between tw:gap-3 tw:pt-3 tw:text-xs"
        style={{ color: T.textMuted, borderTop: `1px solid ${T.borderLight}` }}
      >
        <span>{structure && sections > 0 ? `${sections} sections` : null}</span>
        <a
          href={contentSystemHref(row)}
          className="tw:whitespace-nowrap tw:text-sm"
          style={{ color: T.link }}
        >
          {structure ? 'Open guide and example' : 'Open guide'}
        </a>
      </div>
    </Card>
  )
}

function Group({
  title,
  rows,
  narrow,
}: {
  title: string
  rows: ContentSystemRow[]
  narrow: boolean
}) {
  if (rows.length === 0) return null
  return (
    <section className="tw:flex tw:flex-col tw:gap-3" aria-label={title}>
      <h2 className="tw:text-sm tw:font-semibold" style={{ color: T.textSecondary, margin: 0 }}>
        {title} <span style={{ color: T.textMuted }}>{rows.length}</span>
      </h2>
      <div
        className="tw:grid tw:gap-4"
        style={{ gridTemplateColumns: narrow ? '1fr' : 'repeat(auto-fill, minmax(280px, 1fr))' }}
      >
        {rows.map((row) => (
          <ContentSystemCard key={row.ref} row={row} />
        ))}
      </div>
    </section>
  )
}

export function ContentSystemsList({
  rows,
  state,
  narrow,
  searching,
  onAdd,
  onClearSearch,
}: {
  rows: ContentSystemRow[]
  state: 'loading' | 'failed' | 'ready'
  narrow: boolean
  searching: boolean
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
          <Button type="button" variant="outline" size="small" onClick={onClearSearch}>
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
    <div className="tw:flex tw:flex-col tw:gap-8">
      <Group
        title="Document types"
        rows={rows.filter((r) => r.content_kind !== 'style')}
        narrow={narrow}
      />
      <Group
        title="Writing styles"
        rows={rows.filter((r) => r.content_kind === 'style')}
        narrow={narrow}
      />
    </div>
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
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </span>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <AgentPrompt prompt={CONTENT_SYSTEM_PROMPT} />
        <div className="tw:flex tw:flex-col tw:gap-2 tw:pt-2">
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
