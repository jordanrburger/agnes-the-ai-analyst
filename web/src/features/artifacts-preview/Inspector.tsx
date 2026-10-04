import { Button, ButtonInline, DropdownMenu, Link, Sheet, Switch, TextInput } from '@keboola/design'
import {
  ChevronDownIcon,
  ChevronRightIcon,
  EllipsisIcon,
  GlobeIcon,
  LinkIcon,
  LockIcon,
  UsersIcon,
  XIcon,
} from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react'
import { StateView } from '../../patterns'
import { KEYS, WATCH_CHANNELS_PATH, type PreviewApi } from './api'
import { accessCopy, editedText, plural } from './format'
import { RADIUS, SPACE, T, TYPE } from './styles'
import type { AccessLabel, ArtifactPatch, ArtifactRowData, InspectorPresentation } from './types'

const TOPIC_STOPLIST = new Set([
  'draft',
  'final',
  'artifact',
  'artifacts',
  'agnes',
  'document',
  'within',
])
const SHEET_WIDTH = 360
const FACT_GRID: CSSProperties = {
  display: 'grid',
  gridTemplateColumns: '80px minmax(0,1fr)',
  columnGap: SPACE.sm,
  rowGap: SPACE.sm,
}

export function normalizeTopics(keywords: readonly string[] | null | undefined): string[] {
  const out: string[] = []
  for (const raw of keywords ?? []) {
    const topic = raw.toLowerCase().split(/\s+/).filter(Boolean).join(' ')
    if (topic && !TOPIC_STOPLIST.has(topic) && !out.includes(topic)) out.push(topic)
  }
  return out
}

interface Model {
  id: string
  title: string
  summary: string | null
  ownerName: string | null
  madeBy: string | null
  access: AccessLabel | null
  version: number | null
  opens: number | null
  openComments: number | null
  topics: string[]
  url: string | null
  updatedAt: string | null
  mine: boolean
  labels: string[] | null
}

export function modelFromRow(row: ArtifactRowData, userId: string | null): Model {
  return {
    id: row.id,
    title: row.title || 'Untitled',
    summary: row.head_summary ?? null,
    ownerName: row.owner_name || row.owner_email || null,
    madeBy: row.created_by_agent_name ?? null,
    access: row.access_label ?? null,
    version: row.head_version ?? null,
    opens: row.opens_total ?? null,
    openComments: row.open_comments ?? null,
    topics: normalizeTopics(row.head_keywords),
    url: row.url ?? null,
    updatedAt: row.updated_at ?? null,
    mine: userId !== null && row.owner_user_id === userId,
    labels: row.my_tags ?? [],
  }
}

function detailHref(id: string, anchor?: string): string {
  return `/artifacts/${encodeURIComponent(id)}${anchor ? `#${anchor}` : ''}`
}

const ACCESS_ICON = {
  only_owner: LockIcon,
  selected: UsersIcon,
  everyone: GlobeIcon,
  public: LinkIcon,
} as const

function errorText(error: unknown): string {
  return error instanceof Error && error.message
    ? `Could not save: ${error.message}`
    : 'Could not save. Try again.'
}

function readershipText(row: ArtifactRowData | null): string | null {
  if (!row) return null
  if (row.readership_enabled !== true) return 'Not tracked'
  if (row.opens_total == null) return 'Tracked'
  const people = row.opens_unique ?? 0
  return `${plural(row.opens_total, 'open')} · ${people} ${people === 1 ? 'person' : 'people'}`
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt style={{ ...TYPE.meta, lineHeight: '20px', margin: 0 }}>{label}</dt>
      <dd
        style={{
          margin: 0,
          minWidth: 0,
          fontSize: 13,
          lineHeight: '20px',
          color: T.text,
          overflowWrap: 'anywhere',
        }}
      >
        {children}
      </dd>
    </>
  )
}

function Line({ children }: { children: ReactNode }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: SPACE.sm, flexWrap: 'wrap' }}>
      {children}
    </span>
  )
}

function Muted({ children }: { children: ReactNode }) {
  return <span style={{ color: T.textSecondary }}>{children}</span>
}

function FieldError({ message }: { message?: string }) {
  if (!message) return null
  return (
    <p role="alert" style={{ ...TYPE.meta, color: T.warnInk, margin: `${SPACE.xs}px 0 0` }}>
      {message}
    </p>
  )
}

function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h3 style={{ ...TYPE.sectionLabel, margin: `0 0 ${SPACE.sm}px`, textTransform: 'uppercase' }}>
      {children}
    </h3>
  )
}

interface InspectorProps {
  id: string
  row?: ArtifactRowData
  api: PreviewApi
  currentUserId: string | null
  presentation: InspectorPresentation
  onClose: () => void
  onWatch: (row: ArtifactRowData) => void
  onCopyLink: (row: ArtifactRowData) => void
  onChanged: () => void
  needsChannel?: boolean
}

function spaPortalContainer(): HTMLElement | undefined {
  if (typeof document === 'undefined') return undefined
  return document.querySelector<HTMLElement>('[data-agnes-spa-portal]') ?? undefined
}

export function Inspector({
  id,
  row,
  api,
  currentUserId,
  presentation,
  onClose,
  onWatch,
  onCopyLink,
  onChanged,
  needsChannel = false,
}: InspectorProps) {
  const [label, setLabel] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [pending, setPending] = useState<Record<string, boolean>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [applied, setApplied] = useState<{ base: ArtifactRowData | null; values: ArtifactPatch }>({
    base: null,
    values: {},
  })
  const fetched = useQuery({
    queryKey: KEYS.detail(id),
    queryFn: () => api.one(id),
    enabled: !row,
  })

  const source = row ?? fetched.data ?? null
  const live = applied.base === source ? applied.values : {}
  const view: ArtifactRowData | null = source ? { ...source, ...live } : null
  const model: Model | null = view ? modelFromRow(view, currentUserId) : null
  const caps = view?.capabilities
  const canEdit = caps?.edit === true
  const canShare = caps?.share === true
  const chatOnInstance = caps?.ask_agnes === true
  const trashed = view?.status === 'trashed'
  const canConfigure = canEdit && !trashed

  const run = async (key: string, action: () => Promise<unknown>, revert?: () => void) => {
    setPending((p) => ({ ...p, [key]: true }))
    setErrors((e) => ({ ...e, [key]: '' }))
    try {
      await action()
      onChanged()
    } catch (error) {
      revert?.()
      setErrors((e) => ({ ...e, [key]: errorText(error) }))
    } finally {
      setPending((p) => ({ ...p, [key]: false }))
    }
  }

  const change = (key: string, body: ArtifactPatch) => {
    if (!source) return
    const before = live
    setApplied({ base: source, values: { ...live, ...body } })
    void run(
      key,
      () => api.patch(source.id, body),
      () => setApplied({ base: source, values: before }),
    )
  }

  const addLabel = () => {
    const value = label.trim()
    if (!value || !model) return
    setLabel('')
    void run('tags', () => api.setTags(model.id, { add: [value] }))
  }

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return
    if (!event.currentTarget.contains(event.target as Node)) return
    event.preventDefault()
    onClose()
  }

  const toggle = (
    key: string,
    name: string,
    checked: boolean,
    field: Exclude<keyof ArtifactPatch, 'status'>,
  ) => (
    <>
      <Switch
        size="small"
        aria-label={name}
        checked={checked}
        disabled={pending[key] === true}
        onCheckedChange={(next) => change(key, { [field]: next })}
      />
      <FieldError message={errors[key]} />
    </>
  )

  const AccessIcon = model?.access ? ACCESS_ICON[model.access] : null

  const readership = readershipText(view)

  const body = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: SPACE.lg }}>
      {needsChannel && (
        <div
          role="alert"
          style={{
            ...TYPE.body,
            color: T.warnInk,
            background: T.warnBg,
            border: `1px solid ${T.warnLine}`,
            borderRadius: RADIUS.item,
            padding: SPACE.md,
          }}
        >
          Watching needs a place to send updates first.{' '}
          <a href={WATCH_CHANNELS_PATH}>Set up a watch channel</a>
        </div>
      )}
      {!model && fetched.isPending && <StateView state="loading" message="Loading artifact…" />}
      {!model && (fetched.isError || fetched.data === null) && (
        <StateView state="not_found" message="This artifact is not available to you." />
      )}
      {model && view && (
        <>
          <div style={{ display: 'flex', flexDirection: 'column', gap: SPACE.xs }}>
            <h2
              style={{
                ...TYPE.title,
                margin: 0,
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
                overflowWrap: 'anywhere',
              }}
            >
              {model.title}
            </h2>
            {model.summary && (
              <p style={{ ...TYPE.body, margin: 0, overflowWrap: 'anywhere' }}>{model.summary}</p>
            )}
          </div>
          <dl
            aria-label="Details"
            style={{ display: 'flex', flexDirection: 'column', gap: SPACE.md, margin: 0 }}
          >
            <div style={FACT_GRID}>
              <Fact label="Status">
                <Line>
                  <span>{trashed ? 'Trashed' : view.status === 'final' ? 'Final' : 'Draft'}</span>
                  {canEdit && !trashed && (
                    <ButtonInline
                      type="button"
                      disabled={pending.status === true}
                      onClick={() =>
                        change('status', { status: view.status === 'final' ? 'draft' : 'final' })
                      }
                    >
                      {view.status === 'final' ? 'Reopen as draft' : 'Mark as final'}
                    </ButtonInline>
                  )}
                </Line>
                <FieldError message={errors.status} />
              </Fact>
              <Fact label="Owner">{model.mine ? 'You' : (model.ownerName ?? '—')}</Fact>
              {model.madeBy && <Fact label="Made by">{model.madeBy}</Fact>}
              <Fact label="Access">
                <Line>
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: SPACE.xs,
                      color: model.access === 'public' ? T.warnInk : T.text,
                    }}
                  >
                    {AccessIcon && <AccessIcon size={13} aria-hidden="true" />}
                    {accessCopy(model.access, model.mine)}
                  </span>
                  {canShare && (
                    <Link href={detailHref(model.id, 'pd-access-panel')}>Change sharing…</Link>
                  )}
                </Line>
              </Fact>
            </div>
            <div
              style={{
                ...FACT_GRID,
                borderTop: `1px solid ${T.borderLight}`,
                paddingTop: SPACE.md,
              }}
            >
              <Fact label="Ask Agnes">
                {canConfigure && chatOnInstance ? (
                  <Line>
                    {toggle('chat', 'Ask Agnes', view.chat_enabled === true, 'chat_enabled')}
                    <Muted>{view.chat_enabled ? 'On' : 'Off'}</Muted>
                  </Line>
                ) : chatOnInstance ? (
                  <Muted>{view.chat_enabled ? 'On' : 'Off'}</Muted>
                ) : (
                  <Muted>Not available on this instance</Muted>
                )}
              </Fact>
              <Fact label="Readers">
                {canConfigure ? (
                  <Line>
                    {toggle(
                      'readers',
                      'Track reading stats',
                      view.readership_enabled === true,
                      'readership_enabled',
                    )}
                    <span>{readership}</span>
                  </Line>
                ) : (
                  readership
                )}
              </Fact>
              <Fact label="Comments">
                <Line>
                  <span>{`${model.openComments ?? 0} open`}</span>
                  {view.review_url && <Link href={view.review_url}>Review →</Link>}
                </Line>
              </Fact>
              <Fact label="Version">
                <Line>
                  <span>
                    {model.version === null ? '—' : `v${model.version}`} ·{' '}
                    {editedText(model.updatedAt)}
                  </span>
                  {view.versions_url && <Link href={view.versions_url}>History →</Link>}
                </Line>
              </Fact>
              {view.data_mode && view.data_mode !== 'none' && (
                <Fact label="Live data">
                  <Line>
                    <span>
                      {view.data_mode === 'viewer'
                        ? 'Each reader sees their own'
                        : 'Same for everyone'}
                    </span>
                    <Link href={detailHref(model.id, 'pd-data')}>Data settings →</Link>
                  </Line>
                </Fact>
              )}
            </div>
          </dl>
          {canConfigure && (
            <section aria-label="Comment settings">
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-expanded={settingsOpen}
                aria-controls="comment-settings-panel"
                onClick={() => setSettingsOpen((open) => !open)}
                style={{
                  display: 'flex',
                  width: '100%',
                  justifyContent: 'space-between',
                  color: T.textSecondary,
                  padding: `0 ${SPACE.xs}px`,
                }}
              >
                <span>Comment settings</span>
                {settingsOpen ? (
                  <ChevronDownIcon size={14} aria-hidden="true" />
                ) : (
                  <ChevronRightIcon size={14} aria-hidden="true" />
                )}
              </Button>
              {settingsOpen && (
                <div
                  id="comment-settings-panel"
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: SPACE.sm,
                    padding: `${SPACE.sm}px ${SPACE.xs}px 0`,
                  }}
                >
                  <div
                    style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm, ...TYPE.body }}
                  >
                    {toggle(
                      'commentsOpen',
                      'Anyone who can open it may comment',
                      view.comments_open !== false,
                      'comments_open',
                    )}
                    <span>Anyone who can open it may comment</span>
                  </div>
                  <div
                    style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm, ...TYPE.body }}
                  >
                    {toggle(
                      'commentsVisible',
                      'Comments visible to everyone who can open it',
                      view.comments_visible !== false,
                      'comments_visible',
                    )}
                    <span>Comments visible to everyone who can open it</span>
                  </div>
                </div>
              )}
            </section>
          )}
          <section aria-label="Topics">
            <SectionTitle>Topics</SectionTitle>
            {model.topics.length > 0 ? (
              <ul
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: SPACE.xs,
                  listStyle: 'none',
                  margin: 0,
                  padding: 0,
                }}
              >
                {model.topics.map((topic) => (
                  <li
                    key={topic}
                    style={{
                      ...TYPE.meta,
                      background: T.surfaceSunken,
                      borderRadius: T.radiusPill,
                      padding: `0 ${SPACE.sm}px`,
                    }}
                  >
                    #{topic}
                  </li>
                ))}
              </ul>
            ) : (
              <p style={{ ...TYPE.meta, margin: 0 }}>No topics yet.</p>
            )}
          </section>
          {model.labels !== null && (
            <section aria-label="My labels">
              <SectionTitle>My labels</SectionTitle>
              {model.labels.length > 0 && (
                <ul
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: SPACE.xs,
                    listStyle: 'none',
                    margin: `0 0 ${SPACE.sm}px`,
                    padding: 0,
                  }}
                >
                  {model.labels.map((tag) => (
                    <li key={tag}>
                      <Button
                        type="button"
                        variant="outline"
                        size="small"
                        aria-label={`Remove label ${tag}`}
                        disabled={pending.tags === true}
                        onClick={() =>
                          void run('tags', () => api.setTags(model.id, { remove: [tag] }))
                        }
                      >
                        {tag} <span aria-hidden="true">×</span>
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
              <div style={{ display: 'flex', gap: SPACE.sm }}>
                <TextInput
                  aria-label="New label"
                  placeholder="Add a label"
                  sizing="small"
                  value={label}
                  disabled={pending.tags === true}
                  onValueChange={setLabel}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') addLabel()
                  }}
                />
                <Button
                  type="button"
                  size="small"
                  variant="outline"
                  disabled={pending.tags === true}
                  onClick={addLabel}
                >
                  Add label
                </Button>
              </div>
              <FieldError message={errors.tags} />
            </section>
          )}
        </>
      )}
    </div>
  )

  const footer =
    source && view && model ? (
      <div style={{ display: 'flex', flexDirection: 'column', gap: SPACE.xs }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm }}>
          {model.url && (
            <Button asChild size="small">
              <a href={model.url}>Open</a>
            </Button>
          )}
          <Button type="button" variant="outline" size="small" onClick={() => onCopyLink(source)}>
            Copy link
          </Button>
          <Button type="button" variant="outline" size="small" onClick={() => onWatch(source)}>
            {source.i_watch ? 'Unwatch' : 'Watch'}
          </Button>
          <DropdownMenu>
            <DropdownMenu.Trigger asChild>
              <Button
                type="button"
                variant="outline"
                size="icon-sm"
                aria-label="More actions"
                style={{ marginLeft: 'auto' }}
              >
                <EllipsisIcon size={14} aria-hidden="true" />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end">
              <DropdownMenu.Item asChild>
                <a href={detailHref(model.id)}>Details page</a>
              </DropdownMenu.Item>
              {canEdit && (
                <DropdownMenu.Item
                  disabled={pending.trash === true}
                  onSelect={() =>
                    void run('trash', () => (trashed ? api.restore(model.id) : api.trash(model.id)))
                  }
                >
                  {trashed ? 'Restore' : 'Move to trash'}
                </DropdownMenu.Item>
              )}
            </DropdownMenu.Content>
          </DropdownMenu>
        </div>
        <FieldError message={errors.trash} />
      </div>
    ) : null

  if (presentation === 'inline') {
    return (
      <aside
        aria-label="Artifact details"
        onKeyDown={onKeyDown}
        style={{
          flex: '1 1 auto',
          minHeight: 0,
          display: 'flex',
          flexDirection: 'column',
          boxSizing: 'border-box',
          background: T.surface,
          fontFamily: T.font,
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'flex-end',
            padding: `${SPACE.xs}px ${SPACE.sm}px 0`,
          }}
        >
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label="Close details"
            onClick={onClose}
          >
            <XIcon size={14} aria-hidden="true" />
          </Button>
        </div>
        <div
          style={{
            flex: '1 1 auto',
            minHeight: 0,
            overflowY: 'auto',
            padding: `0 ${SPACE.lg}px ${SPACE.lg}px`,
          }}
        >
          {body}
        </div>
        {footer && (
          <div
            style={{
              flex: '0 0 auto',
              padding: SPACE.md,
              borderTop: `1px solid ${T.borderLight}`,
              background: T.surface,
            }}
          >
            {footer}
          </div>
        )}
      </aside>
    )
  }

  const width = presentation === 'fullscreen' ? '100vw' : SHEET_WIDTH
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <Sheet.Content
        side="right"
        container={spaPortalContainer()}
        style={{ width, maxWidth: '100vw' }}
      >
        <Sheet.Header title="Artifact details" />
        <Sheet.Body>{body}</Sheet.Body>
        {footer && <Sheet.Footer>{footer}</Sheet.Footer>}
      </Sheet.Content>
    </Sheet>
  )
}
