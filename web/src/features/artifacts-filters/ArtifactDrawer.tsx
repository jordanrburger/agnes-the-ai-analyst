import {
  Button,
  ButtonInline,
  DropdownMenu,
  Select,
  Separator,
  StatusDot,
  Switch,
  TextInput,
  Toggle,
  ToggleGroup,
  Tooltip,
  type SelectItem,
} from '@keboola/design'
import {
  EllipsisIcon,
  ExternalLink,
  Eye,
  Maximize2,
  MessageSquare,
  Pencil,
  X,
} from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { plural } from '../artifacts-preview/format'
import { T } from '../artifacts-preview/styles'
import type { ArtifactPatch, ArtifactRowData } from '../artifacts-preview/types'
import { KEYS, type FiltersApi } from './api'
import { ArtifactSharing, ReaderAccess } from './ArtifactSharing'
import { agentOwner, dateText, ownerName, type FocusRequest } from './columns'
import type { TagCount } from './TagsField'
import { TagsField } from './TagsField'

export interface DrawerVersion {
  number: number
  note?: string | null
  finalized_at?: string | null
  reserved_at?: string | null
}

export interface ArtifactDrawerProps {
  api: FiltersApi
  row: ArtifactRowData
  me: string | null
  focusRequest?: FocusRequest
  versions?: DrawerVersion[]
  tagCounts: readonly TagCount[]
  settingsHref: string
  busy: boolean
  patching: boolean
  statusPending?: 'final' | 'draft'
  inSheet?: boolean
  onClose: () => void
  onWatch: () => void
  onCopyLink: () => void
  onRename: (title: string) => void
  onSetStatus: (status: 'final' | 'draft') => void
  onPatch: (body: ArtifactPatch) => void
  onSetTags: (change: { add: string[]; remove: string[] }) => Promise<unknown>
  onSharingChanged: () => void
  onTrash: () => void
  onRestore: () => void
}

const SHEET_WIDTH = 'min(28rem, calc(100vw - 4rem))'
const FOCUS_TRIES = 20
const FOCUS_RETRY_MS = 100
const PROPERTY_GRID = {
  display: 'grid',
  gridTemplateColumns: '6.5rem minmax(0, 1fr)',
  columnGap: 'var(--space-3)',
  rowGap: 'var(--space-3)',
  alignItems: 'center',
  margin: 0,
} as const

export function readersText(row: ArtifactRowData): string {
  const what = 'Shows how often it is opened and by how many people.'
  if (row.readership_enabled !== true || row.opens_total == null) return what
  const people = row.opens_unique ?? 0
  return `${what} So far ${plural(row.opens_total, 'open')} by ${people} ${people === 1 ? 'person' : 'people'}.`
}

function dataText(row: ArtifactRowData): string {
  if (!row.data_mode || row.data_mode === 'none') return 'Static'
  return row.data_mode === 'viewer'
    ? 'Live, each reader sees their own'
    : 'Live, the same for everyone'
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="tw:flex tw:flex-col tw:gap-3">
      <h3 id={id} className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
        {title}
      </h3>
      {children}
    </section>
  )
}

function Property({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="tw:text-sm" style={{ color: T.textMuted }}>
        {label}
      </dt>
      <dd className="tw:min-w-0 tw:text-sm" style={{ color: T.text, margin: 0 }}>
        {children}
      </dd>
    </>
  )
}

function Title({
  row,
  canEdit,
  onRename,
}: {
  row: ArtifactRowData
  canEdit: boolean
  onRename: (title: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(row.title ?? '')
  useEffect(() => {
    setEditing(false)
  }, [row.id])
  useEffect(() => {
    if (!editing) setDraft(row.title ?? '')
  }, [row.title, editing])
  if (editing)
    return (
      <form
        className="tw:flex tw:min-w-0 tw:flex-1 tw:items-center tw:gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          const next = draft.trim()
          if (next && next !== row.title) onRename(next)
          setEditing(false)
        }}
      >
        <TextInput
          aria-label="Title"
          autoFocus
          value={draft}
          onValueChange={setDraft}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation()
              setEditing(false)
              setDraft(row.title ?? '')
            }
          }}
        />
        <Button type="submit" variant="primary" size="small">
          Save
        </Button>
        <Button
          type="button"
          variant="invisible"
          size="small"
          onClick={() => {
            setEditing(false)
            setDraft(row.title ?? '')
          }}
        >
          Cancel
        </Button>
      </form>
    )
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-1 tw:items-start tw:gap-1">
      <h2
        id="artifact-drawer-title"
        className="tw:text-lg tw:font-semibold"
        style={{ color: T.text, margin: 0, overflowWrap: 'anywhere' }}
      >
        {row.title || 'Untitled artifact'}
      </h2>
      {canEdit && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label="Rename"
          onClick={() => setEditing(true)}
        >
          <Pencil aria-hidden size={14} />
        </Button>
      )}
    </div>
  )
}

function StatusValue({
  row,
  canEdit,
  pending,
  onSetStatus,
}: {
  row: ArtifactRowData
  canEdit: boolean
  pending?: 'final' | 'draft'
  onSetStatus: (status: 'final' | 'draft') => void
}) {
  const trashed = row.status === 'trashed'
  if (canEdit && !trashed)
    return (
      <ToggleGroup
        type="single"
        size="small"
        aria-label="Status"
        value={pending ?? (row.status === 'final' ? 'final' : 'draft')}
        onValueChange={(next) => {
          if (next === 'final' || next === 'draft') onSetStatus(next)
        }}
      >
        <ToggleGroup.Item value="draft">Draft</ToggleGroup.Item>
        <ToggleGroup.Item value="final">Final</ToggleGroup.Item>
      </ToggleGroup>
    )
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1.5">
      <StatusDot status={trashed ? 'warning' : row.status === 'final' ? 'success' : 'neutral'} />
      {trashed ? 'In trash' : row.status === 'final' ? 'Final' : 'Draft'}
    </span>
  )
}

const COMMENT_RULES: SelectItem[] = [
  { value: 'open', label: 'Everyone who can open it' },
  { value: 'roles', label: 'Only Commenters and Editors' },
]

interface CommentThread {
  id: string
  author_name?: string | null
  body?: string | null
  title?: string | null
  created_at?: string | null
  selector?: Record<string, unknown> | null
  replies?: unknown[] | null
  url?: string | null
}

export function quoteOf(thread: CommentThread): string | null {
  const exact = thread.selector?.exact
  return typeof exact === 'string' && exact.trim() ? exact.trim() : null
}

function CommentPreview({ thread }: { thread: CommentThread }) {
  const when = dateText(thread.created_at)
  const quote = quoteOf(thread)
  const replies = thread.replies?.length ?? 0
  const text = thread.title || thread.body || ''
  return (
    <li className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:flex tw:items-baseline tw:gap-2 tw:text-sm">
        <span className="tw:font-semibold" style={{ color: T.text }}>
          {thread.author_name || 'Someone'}
        </span>
        <span className="tw:text-xs" title={when.title} style={{ color: T.textMuted }}>
          {when.label}
        </span>
      </span>
      {quote && (
        <span
          className="tw:truncate tw:text-xs"
          title={quote}
          style={{
            color: T.textMuted,
            borderLeft: `2px solid ${T.border}`,
            paddingLeft: 'var(--space-2)',
          }}
        >
          {quote}
        </span>
      )}
      <span className="tw:line-clamp-2 tw:text-sm" style={{ color: T.textSecondary }}>
        {text}
      </span>
      {(replies > 0 || thread.url) && (
        <span
          className="tw:flex tw:items-center tw:gap-3 tw:text-xs"
          style={{ color: T.textMuted }}
        >
          {replies > 0 && <span>{plural(replies, 'reply')}</span>}
          {thread.url && (
            <ButtonInline asChild>
              <a href={thread.url} target="_blank" rel="noopener noreferrer">
                Reply
              </a>
            </ButtonInline>
          )}
        </span>
      )}
    </li>
  )
}

function Comments({
  api,
  row,
  canEdit,
  patching,
  onPatch,
}: {
  api: FiltersApi
  row: ArtifactRowData
  canEdit: boolean
  patching: boolean
  onPatch: (body: ArtifactPatch) => void
}) {
  const count = row.open_comments ?? 0
  const comments = useQuery({
    queryKey: [...KEYS.comments(row.id), count],
    queryFn: () => api.openComments(row.id),
    enabled: count > 0,
    staleTime: 30_000,
  })
  const threads = ((comments.data?.data ?? []) as CommentThread[]).slice(0, 3)
  const final = row.status === 'final'
  return (
    <Section id="drawer-comments" title={count > 0 ? `Comments · ${count} open` : 'Comments'}>
      {count === 0 && (
        <span
          className="tw:flex tw:items-center tw:gap-2 tw:text-sm"
          style={{ color: T.textMuted }}
        >
          <MessageSquare aria-hidden size={14} />
          No open comments
        </span>
      )}
      {count > 0 && comments.isPending && (
        <span className="tw:text-sm" style={{ color: T.textMuted }}>
          Loading comments…
        </span>
      )}
      {threads.length > 0 && (
        <ul
          aria-label="Latest open comments"
          className="tw:flex tw:flex-col tw:gap-4"
          style={{ margin: 0, padding: 0, listStyle: 'none' }}
        >
          {threads.map((thread) => (
            <CommentPreview key={thread.id} thread={thread} />
          ))}
        </ul>
      )}
      {count > 0 && row.review_url && (
        <span>
          <ButtonInline asChild>
            <a href={row.review_url} target="_blank" rel="noopener noreferrer">
              {count > threads.length ? `See all ${count} in review mode` : 'Open review mode'}
            </a>
          </ButtonInline>
        </span>
      )}
      {canEdit && (
        <div className="tw:flex tw:flex-col tw:gap-3 tw:pt-1">
          <div className="tw:flex tw:flex-col tw:gap-1">
            <span
              id="drawer-comment-rule"
              className="tw:text-xs tw:font-semibold"
              style={{ color: T.textSecondary }}
            >
              Who can comment
            </span>
            <Select
              aria-labelledby="drawer-comment-rule"
              sizing="small"
              items={COMMENT_RULES}
              value={row.comments_open !== false ? 'open' : 'roles'}
              disabled={patching || final}
              onValueChange={(next) => onPatch({ comments_open: next === 'open' })}
            />
            <span className="tw:text-xs" style={{ color: T.textMuted }}>
              {final
                ? 'Comments are closed while it is final. The choice above applies again if you reopen it as a draft.'
                : row.comments_open !== false
                  ? 'Anyone who can open it may leave comments.'
                  : 'Readers can only read. Give people the Commenter role under Access to let them comment.'}
            </span>
          </div>
          <Switch
            size="small"
            position="end"
            checked={row.comments_visible !== false}
            disabled={patching}
            description="When off, each person sees only their own comments. Editors always see all."
            onCheckedChange={(next) => onPatch({ comments_visible: next })}
          >
            Everyone sees all comments
          </Switch>
        </div>
      )}
    </Section>
  )
}

function Readers({
  row,
  patching,
  onPatch,
}: {
  row: ArtifactRowData
  patching: boolean
  onPatch: (body: ArtifactPatch) => void
}) {
  const chatAvailable = row.capabilities?.ask_agnes === true
  return (
    <Section id="drawer-readers" title="For readers">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <Switch
          size="small"
          position="end"
          checked={row.readership_enabled === true}
          disabled={patching}
          description={readersText(row)}
          onCheckedChange={(next) => onPatch({ readership_enabled: next })}
        >
          Count readers
        </Switch>
        {chatAvailable && (
          <Switch
            size="small"
            position="end"
            checked={row.chat_enabled === true}
            disabled={patching}
            description="Readers can ask Agnes questions about it."
            onCheckedChange={(next) => onPatch({ chat_enabled: next })}
          >
            Ask Agnes
          </Switch>
        )}
      </div>
    </Section>
  )
}

function Versions({ row, versions }: { row: ArtifactRowData; versions?: DrawerVersion[] }) {
  if (!versions?.length && !row.versions_url) return null
  return (
    <Section id="drawer-versions" title="Versions">
      {versions && versions.length > 0 && (
        <ol
          aria-label="Recent versions"
          className="tw:flex tw:flex-col tw:gap-2"
          style={{ margin: 0, padding: 0, listStyle: 'none' }}
        >
          {versions.slice(0, 3).map((v) => {
            const when = dateText(v.finalized_at ?? v.reserved_at)
            return (
              <li
                key={v.number}
                className="tw:flex tw:min-w-0 tw:items-baseline tw:gap-2 tw:text-sm"
              >
                <span className="tw:shrink-0 tw:font-semibold" style={{ color: T.text }}>
                  v{v.number}
                </span>
                <span
                  className="tw:min-w-0 tw:flex-1 tw:truncate"
                  title={v.note ?? undefined}
                  style={{ color: T.textSecondary }}
                >
                  {v.note}
                </span>
                <span
                  className="tw:shrink-0 tw:text-xs"
                  title={when.title}
                  style={{ color: T.textMuted }}
                >
                  {when.label}
                </span>
              </li>
            )
          })}
        </ol>
      )}
      {row.versions_url && (
        <span>
          <ButtonInline asChild>
            <a href={row.versions_url} target="_blank" rel="noopener noreferrer">
              All versions and changes
            </a>
          </ButtonInline>
        </span>
      )}
    </Section>
  )
}

export function ArtifactDrawer({
  api,
  row,
  me,
  focusRequest,
  versions,
  tagCounts,
  settingsHref,
  busy,
  patching,
  statusPending,
  inSheet = false,
  onClose,
  onWatch,
  onCopyLink,
  onRename,
  onSetStatus,
  onPatch,
  onSetTags,
  onSharingChanged,
  onTrash,
  onRestore,
}: ArtifactDrawerProps) {
  const canEdit = row.capabilities?.edit === true
  const canShare = row.capabilities?.share === true
  const trashed = row.status === 'trashed'
  const watching = row.i_watch === true
  const canCopy = Boolean(row.url) && !trashed
  const canTrash = canEdit && !trashed
  const fullPageLabel = canEdit ? 'Open details and settings page' : 'Open details page'
  const agent = row.created_by_agent_name
  const edited = dateText(row.updated_at)
  const created = dateText(row.created_at)
  const tagsRef = useRef<HTMLElement | null>(null)
  const sharingRef = useRef<HTMLElement | null>(null)
  const groups = useQuery({
    queryKey: KEYS.shareGroups,
    queryFn: api.shareGroups,
    staleTime: 5 * 60_000,
    enabled: !canShare,
  })
  const requestSeq = focusRequest?.seq ?? 0
  const requestFocus = focusRequest?.focus
  useEffect(() => {
    if (!requestSeq) return
    let tries = 0
    let timer = 0
    const attempt = () => {
      const target = requestFocus === 'sharing' ? sharingRef.current : tagsRef.current
      const control = target?.querySelector<HTMLElement>(
        requestFocus === 'sharing' ? 'input[role="combobox"]' : '[data-tags-trigger]',
      )
      if (control && !(control as HTMLButtonElement).disabled) {
        target?.scrollIntoView({ block: 'center' })
        control.focus({ preventScroll: true })
        if (requestFocus === 'tags') control.click()
        return
      }
      tries += 1
      if (tries < FOCUS_TRIES) timer = window.setTimeout(attempt, FOCUS_RETRY_MS)
    }
    timer = window.setTimeout(attempt, 0)
    return () => window.clearTimeout(timer)
  }, [requestSeq, requestFocus])

  return (
    <div
      className="tw:flex tw:flex-col tw:gap-6"
      style={inSheet ? { width: SHEET_WIDTH } : undefined}
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <div
          role="toolbar"
          aria-label="Artifact actions"
          className="tw:flex tw:items-center tw:gap-1"
        >
          {row.url && !trashed && (
            <Button asChild variant="primary" size="small">
              <a href={row.url} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden size={14} />
                Open
              </a>
            </Button>
          )}
          {trashed && canEdit && (
            <Button type="button" variant="primary" size="small" onClick={onRestore}>
              Restore
            </Button>
          )}
          {!trashed && (
            <Tooltip
              tooltip={
                watching ? 'Watching. Select to stop.' : 'Watch for new versions and comments'
              }
              triggerAsChild
            >
              <Toggle
                size="small"
                variant="ghost"

                pressed={watching}
                disabled={busy}
                onPressedChange={onWatch}
                icon={<Eye aria-hidden size={16} />}
              >
                {watching ? 'Watching' : 'Watch'}
              </Toggle>
            </Tooltip>
          )}
          {canCopy || canTrash ? (
            <DropdownMenu>
              <DropdownMenu.Trigger asChild>
                <Button type="button" variant="invisible" size="small" aria-label="More actions">
                  <EllipsisIcon aria-hidden size={16} />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="start">
                {canCopy && <DropdownMenu.Item onSelect={onCopyLink}>Copy link</DropdownMenu.Item>}
                {canCopy && canTrash && <DropdownMenu.Separator />}
                {canTrash && (
                  <DropdownMenu.Item onSelect={onTrash}>Move to trash</DropdownMenu.Item>
                )}
              </DropdownMenu.Content>
            </DropdownMenu>
          ) : null}
          <span className="tw:ml-auto tw:flex tw:items-center tw:gap-1">
            <Tooltip tooltip={fullPageLabel} triggerAsChild>
              <Button asChild variant="invisible" size="small">
                <a href={settingsHref} aria-label={fullPageLabel}>
                  <Maximize2 aria-hidden size={16} />
                </a>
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
        <Title row={row} canEdit={canEdit && !trashed} onRename={onRename} />
        <span className="tw:text-xs" style={{ color: T.textMuted }}>
          {row.head_version ? `v${row.head_version} · ` : ''}
          <span title={edited.title}>Edited {edited.label.toLowerCase()}</span>
        </span>
        {row.head_summary && (
          <p
            className="tw:line-clamp-2 tw:text-sm"
            title={row.head_summary}
            style={{ color: T.textSecondary, margin: 0 }}
          >
            {row.head_summary}
          </p>
        )}
      </div>

      <dl aria-label="Properties" style={PROPERTY_GRID}>
        <Property label="Status">
          <StatusValue
            row={row}
            canEdit={canEdit}
            pending={statusPending}
            onSetStatus={onSetStatus}
          />
        </Property>
        <Property label="Owner">{ownerName(row, me)}</Property>
        {agent && (
          <Property label="Made by">
            {agent}
            <span style={{ color: T.textMuted }}>, {agentOwner(row, me)}</span>
          </Property>
        )}
        <Property label="Data">
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-2">
            {dataText(row)}
            {canEdit && !trashed && row.data_mode && row.data_mode !== 'none' && (
              <ButtonInline asChild>
                <a href={`${settingsHref}#pd-data`}>Settings</a>
              </ButtonInline>
            )}
          </span>
        </Property>
        <Property label="Created">
          <span title={created.title}>{created.label}</span>
        </Property>
        {!trashed && (
          <>
            <dt className="tw:self-start tw:pt-1 tw:text-sm" style={{ color: T.textMuted }}>
              Your tags
            </dt>
            <dd ref={tagsRef} className="tw:min-w-0" style={{ margin: 0 }}>
              <TagsField
                key={row.id}
                value={row.my_tags ?? []}
                tagCounts={tagCounts}
                onChange={onSetTags}
              />
            </dd>
          </>
        )}
      </dl>

      <Separator orientation="horizontal" />

      <section
        ref={sharingRef}
        aria-labelledby="drawer-sharing"
        className="tw:flex tw:flex-col tw:gap-3"
        style={{ scrollMarginTop: 'var(--space-4)' }}
      >
        <h3
          id="drawer-sharing"
          className="tw:text-sm tw:font-semibold"
          style={{ color: T.text, margin: 0 }}
        >
          Access
        </h3>
        {trashed ? (
          <span className="tw:text-sm" style={{ color: T.textMuted }}>
            It is in the trash. Restore it to change who can open it.
          </span>
        ) : canShare ? (
          <ArtifactSharing key={row.id} api={api} row={row} me={me} onChanged={onSharingChanged} />
        ) : (
          <ReaderAccess row={row} me={me} groups={groups.data ?? []} />
        )}
      </section>

      <Separator orientation="horizontal" />

      <Comments
        api={api}
        row={row}
        canEdit={canEdit && !trashed}
        patching={patching}
        onPatch={onPatch}
      />

      {canEdit && !trashed && (
        <>
          <Separator orientation="horizontal" />
          <Readers row={row} patching={patching} onPatch={onPatch} />
        </>
      )}

      <Separator orientation="horizontal" />

      <Versions row={row} versions={versions} />
    </div>
  )
}
