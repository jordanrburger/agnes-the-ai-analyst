import {
  Button,
  ButtonInline,
  DropdownMenu,
  Modal,
  Select,
  Separator,
  StatusDot,
  TextInput,
  Toggle,
  Tooltip,
  type SelectItem,
} from '@keboola/design'
import {
  ChevronDown,
  EllipsisIcon,
  ExternalLink,
  Eye,
  History,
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
import { DialogHost } from '../../patterns/DialogShell'
import { KEYS, type FiltersApi } from './api'
import { ArtifactSharing, readerAccessText } from './ArtifactSharing'
import {
  ACCESS_ICON,
  accessHint,
  agentOwner,
  dateText,
  ownerName,
  type FocusRequest,
} from './columns'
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
  /** The focus request was acted on: the page clears it, so a drawer that
   *  remounts (docked to sheet on resize) does not act on it again. */
  onFocusHandled?: () => void
  onTrash: () => void
  onRestore: () => void
}

const SHEET_WIDTH = 'min(28rem, calc(100vw - 4rem))'
const FOCUS_TRIES = 20
const FOCUS_RETRY_MS = 100
// One line per property, Linear-style: a muted label column and a value
// column whose controls (status, access) sit on the same baseline as plain
// values, so the block reads as a quiet list rather than a form.
const PROPERTY_GRID = {
  display: 'grid',
  gridTemplateColumns: '6.5rem minmax(0, 1fr)',
  columnGap: 'var(--space-2)',
  rowGap: '2px',
  alignItems: 'center',
  margin: 0,
} as const
const ROW = { minHeight: 32, display: 'flex', alignItems: 'center' } as const
// Centred without a CSS translate: a translated box becomes the frame for
// fixed-position children, which would shrink a confirmation's backdrop
// ("Make it public?") to the Share dialog instead of the whole screen.
const SHARE_DIALOG_POSITION = {
  translate: 'none',
  inset: 0,
  margin: 'auto',
  height: 'fit-content',
} as const
const VALUE_INSET = { paddingLeft: 'var(--space-2)' } as const
const CLAMP_3 = {
  display: '-webkit-box',
  WebkitLineClamp: 3,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
} as const

function dataText(row: ArtifactRowData): string {
  if (!row.data_mode || row.data_mode === 'none') return 'Static'
  return row.data_mode === 'viewer'
    ? 'Live, each reader sees their own'
    : 'Live, the same for everyone'
}

function Property({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="tw:text-sm" style={{ ...ROW, color: T.textMuted }}>
        {label}
      </dt>
      <dd className="tw:min-w-0 tw:text-sm" style={{ ...ROW, color: T.text, margin: 0 }}>
        {children}
      </dd>
    </>
  )
}

/** A plain property value, inset to line up with the button-backed ones. */
function Plain({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span className="tw:min-w-0 tw:truncate" title={title} style={VALUE_INSET}>
      {children}
    </span>
  )
}

function accessText(row: ArtifactRowData, me: string | null): string {
  switch (row.access_label) {
    case 'only_owner':
      return ownerName(row, me) === 'You' ? 'Only you' : 'Only the owner'
    case 'selected':
      return 'Selected people'
    case 'everyone':
      return 'Everyone signed in'
    case 'public':
      return 'Anyone with the link'
    default:
      return '—'
  }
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
  const [hover, setHover] = useState(false)
  // Touch screens have no hover and no double-click: keep the pencil visible.
  const [noHover] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.('(hover: none)').matches === true,
  )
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
    <div
      className="tw:flex tw:min-w-0 tw:flex-1 tw:items-start tw:gap-1"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <h2
        id="artifact-drawer-title"
        className="tw:text-xl tw:font-semibold"
        title={canEdit ? 'Double-click to rename' : undefined}
        onDoubleClick={canEdit ? () => setEditing(true) : undefined}
        style={{ color: T.text, margin: 0, overflowWrap: 'anywhere', lineHeight: 1.3 }}
      >
        {row.title || 'Untitled artifact'}
      </h2>
      {canEdit && (
        // Quiet until wanted: shown on hover, and always when it has
        // keyboard focus, so the title reads as a title, not a form.
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label="Rename"
          onFocus={() => setHover(true)}
          onBlur={() => setHover(false)}
          onClick={() => setEditing(true)}
          style={{ opacity: hover || noHover ? 1 : 0, transition: 'opacity 120ms' }}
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
  const current = pending ?? (row.status === 'final' ? 'final' : 'draft')
  const label = trashed ? 'In trash' : current === 'final' ? 'Final' : 'Draft'
  const dot = (
    <StatusDot status={trashed ? 'warning' : current === 'final' ? 'success' : 'neutral'} />
  )
  if (!canEdit || trashed)
    return (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5" style={VALUE_INSET}>
        {dot}
        {label}
      </span>
    )
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" aria-label={`Status: ${label}`}>
          {dot}
          {label}
          <ChevronDown aria-hidden size={14} style={{ color: T.textMuted }} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        <DropdownMenu.RadioGroup
          value={current}
          onValueChange={(next) => {
            if ((next === 'final' || next === 'draft') && next !== current) onSetStatus(next)
          }}
        >
          <DropdownMenu.RadioItem value="draft" indicator="check" closeOnSelect>
            Draft
          </DropdownMenu.RadioItem>
          <DropdownMenu.RadioItem value="final" indicator="check" closeOnSelect>
            Final
          </DropdownMenu.RadioItem>
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu>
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

function CommentsActivity({ api, row }: { api: FiltersApi; row: ArtifactRowData }) {
  const count = row.open_comments ?? 0
  const comments = useQuery({
    queryKey: [...KEYS.comments(row.id), count],
    queryFn: () => api.openComments(row.id),
    enabled: count > 0,
    staleTime: 30_000,
  })
  const threads = ((comments.data?.data ?? []) as CommentThread[]).slice(0, 3)
  if (count === 0)
    return (
      <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm" style={{ color: T.textMuted }}>
        <MessageSquare aria-hidden size={14} />
        No open comments
      </span>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm" style={{ color: T.text }}>
        <MessageSquare aria-hidden size={14} style={{ color: T.textMuted }} />
        {plural(count, 'open comment')}
      </span>
      {comments.isPending && (
        <span className="tw:text-sm" style={{ color: T.textMuted }}>
          Loading comments…
        </span>
      )}
      {threads.length > 0 && (
        <ul
          aria-label="Latest open comments"
          className="tw:flex tw:flex-col tw:gap-4"
          style={{ margin: 0, paddingLeft: 22, listStyle: 'none' }}
        >
          {threads.map((thread) => (
            <CommentPreview key={thread.id} thread={thread} />
          ))}
        </ul>
      )}
      {row.review_url && (
        <span style={{ paddingLeft: 22 }}>
          <ButtonInline asChild>
            <a href={row.review_url} target="_blank" rel="noopener noreferrer">
              {count > threads.length ? `See all ${count} in review mode` : 'Open review mode'}
            </a>
          </ButtonInline>
        </span>
      )}
    </div>
  )
}

function VersionsActivity({ row, versions }: { row: ArtifactRowData; versions?: DrawerVersion[] }) {
  if (!versions?.length && !row.versions_url) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {versions && versions.length > 0 && (
        <ol
          aria-label="Recent versions"
          className="tw:flex tw:flex-col tw:gap-2"
          style={{ margin: 0, padding: 0, listStyle: 'none' }}
        >
          {versions.slice(0, 3).map((v) => {
            const when = dateText(v.finalized_at ?? v.reserved_at)
            return (
              <li key={v.number} className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:text-sm">
                <History aria-hidden size={14} style={{ color: T.textMuted, flexShrink: 0 }} />
                <span className="tw:shrink-0" style={{ color: T.text }}>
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
        <span style={{ paddingLeft: 22 }}>
          <ButtonInline asChild>
            <a href={row.versions_url} target="_blank" rel="noopener noreferrer">
              All versions and changes
            </a>
          </ButtonInline>
        </span>
      )}
    </div>
  )
}

/** Who may comment: part of who can do what, so it lives in the Share dialog. */
function CommentRule({
  row,
  patching,
  onPatch,
}: {
  row: ArtifactRowData
  patching: boolean
  onPatch: (body: ArtifactPatch) => void
}) {
  const final = row.status === 'final'
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <span
        id="share-comment-rule"
        className="tw:text-sm tw:font-semibold"
        style={{ color: T.text }}
      >
        Who can comment
      </span>
      <Select
        aria-labelledby="share-comment-rule"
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
            : 'Readers can only read. Give people the Commenter role above to let them comment.'}
      </span>
    </div>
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
  onFocusHandled,
  onTrash,
  onRestore,
}: ArtifactDrawerProps) {
  const canEdit = row.capabilities?.edit === true
  const canShare = row.capabilities?.share === true
  const trashed = row.status === 'trashed'
  const watching = row.i_watch === true
  const canCopy = Boolean(row.url) && !trashed
  const canTrash = canEdit && !trashed
  const shareable = canShare && !trashed
  const fullPageLabel = canEdit ? 'Open details and settings page' : 'Open details page'
  const agent = row.created_by_agent_name
  const edited = dateText(row.updated_at)
  const AccessIcon = row.access_label ? ACCESS_ICON[row.access_label] : undefined
  // Open for one artifact only: selecting another row closes it.
  const [shareFor, setShareFor] = useState<string | null>(null)
  const shareOpen = shareFor === row.id
  const setShareOpen = (open: boolean) => setShareFor(open ? row.id : null)
  // Opening Share by its button lands on the people search too, once it loads.
  const [shareFocus, setShareFocus] = useState(0)
  const [tagsFocus, setTagsFocus] = useState(0)
  const lastFocus = useRef({ share: 0, tags: 0 })
  const openShare = () => {
    setShareFor(row.id)
    setShareFocus((n) => n + 1)
  }
  const [shareEl, setShareEl] = useState<HTMLDivElement | null>(null)
  const tagsRef = useRef<HTMLElement | null>(null)
  const sharingRef = useRef<HTMLDivElement | null>(null)
  const groups = useQuery({
    queryKey: KEYS.shareGroups,
    queryFn: api.shareGroups,
    staleTime: 5 * 60_000,
    enabled: !canShare,
  })
  const requestSeq = focusRequest?.seq ?? 0
  const requestFocus = focusRequest?.focus
  const requestId = focusRequest?.id
  const handledSeq = useRef(0)
  const focusHandled = useRef(onFocusHandled)
  focusHandled.current = onFocusHandled
  useEffect(() => {
    // Act once per request, and only when the drawer shows its artifact: the
    // request lands a render before the selection does. Placing the cursor
    // runs in its own effect below, so clearing the request cannot cancel it.
    if (!requestSeq || requestSeq === handledSeq.current || requestId !== row.id) return
    handledSeq.current = requestSeq
    focusHandled.current?.()
    // "Share…" from a row's menu opens the dialog and lands on its people
    // search; "Tag…" lands on the tag picker.
    if (requestFocus === 'sharing') {
      if (shareable) {
        setShareFor(row.id)
        setShareFocus((n) => n + 1)
      }
    } else if (requestFocus === 'tags') setTagsFocus((n) => n + 1)
  }, [requestSeq, requestFocus, requestId, row.id, shareable])
  useEffect(() => {
    if (!shareFocus && !tagsFocus) return
    const sharing = shareFocus > lastFocus.current.share
    lastFocus.current = { share: shareFocus, tags: tagsFocus }
    let tries = 0
    let timer = 0
    const attempt = () => {
      const target = sharing ? sharingRef.current : tagsRef.current
      const control = target?.querySelector<HTMLElement>(
        sharing ? 'input[role="combobox"]' : '[data-tags-trigger]',
      )
      if (control && !(control as HTMLButtonElement).disabled) {
        if (!sharing) target?.scrollIntoView({ block: 'center' })
        control.focus({ preventScroll: true })
        if (!sharing) control.click()
        return
      }
      tries += 1
      if (tries < FOCUS_TRIES) timer = window.setTimeout(attempt, FOCUS_RETRY_MS)
    }
    timer = window.setTimeout(attempt, 0)
    return () => window.clearTimeout(timer)
  }, [shareFocus, tagsFocus])

  const readerAccess = !canShare ? readerAccessText(row, me, groups.data ?? []) : null
  const accessTip = trashed
    ? 'It is in the trash. Restore it to change who can open it.'
    : readerAccess
      ? `${readerAccess.access} ${readerAccess.change}`.trim()
      : accessHint(row, me)
  const accessLabel = (
    <>
      {AccessIcon && <AccessIcon aria-hidden size={14} style={{ color: T.textMuted }} />}
      {accessText(row, me)}
    </>
  )

  return (
    <div
      className="tw:flex tw:flex-col tw:gap-6"
      style={inSheet ? { width: SHEET_WIDTH } : undefined}
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <div className="tw:flex tw:items-center tw:justify-end tw:gap-1">
          {trashed && canEdit && (
            <Button type="button" variant="primary" size="small" onClick={onRestore}>
              Restore
            </Button>
          )}
          {shareable && (
            <Button type="button" variant="outline" size="small" onClick={openShare}>
              Share
            </Button>
          )}
          {row.url && !trashed && (
            <Tooltip tooltip="Open in a new tab" triggerAsChild>
              <Button asChild variant="invisible" size="small">
                <a href={row.url} target="_blank" rel="noopener noreferrer" aria-label="Open">
                  <ExternalLink aria-hidden size={16} />
                </a>
              </Button>
            </Tooltip>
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
                aria-label="Watch"
                pressed={watching}
                disabled={busy}
                onPressedChange={onWatch}
                icon={<Eye aria-hidden size={16} />}
              />
            </Tooltip>
          )}
          {canCopy || canTrash ? (
            <DropdownMenu>
              <DropdownMenu.Trigger asChild>
                <Button type="button" variant="invisible" size="small" aria-label="More actions">
                  <EllipsisIcon aria-hidden size={16} />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="end">
                {canCopy && <DropdownMenu.Item onSelect={onCopyLink}>Copy link</DropdownMenu.Item>}
                {canCopy && canTrash && <DropdownMenu.Separator />}
                {canTrash && (
                  <DropdownMenu.Item onSelect={onTrash}>Move to trash</DropdownMenu.Item>
                )}
              </DropdownMenu.Content>
            </DropdownMenu>
          ) : null}
          <span
            aria-hidden
            className="tw:mx-1"
            style={{ width: 1, height: 16, background: T.border }}
          />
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
        </div>
        <div className="tw:flex tw:flex-col tw:gap-2">
          <Title row={row} canEdit={canEdit && !trashed} onRename={onRename} />
          {row.head_summary && (
            <p
              className="tw:text-sm"
              title={row.head_summary}
              style={{ color: T.textSecondary, margin: 0, lineHeight: 1.5, ...CLAMP_3 }}
            >
              {row.head_summary}
            </p>
          )}
        </div>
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
        <Property label="Access">
          {shareable ? (
            <Tooltip tooltip={`${accessTip}. Select to share.`} triggerAsChild>
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={`Access: ${accessText(row, me)}. Share`}
                onClick={openShare}
              >
                {accessLabel}
              </Button>
            </Tooltip>
          ) : (
            // No hover on a phone: say how they got access, not only on hover.
            <span className="tw:flex tw:min-w-0 tw:flex-col tw:py-1" style={VALUE_INSET}>
              <span className="tw:inline-flex tw:items-center tw:gap-1.5">{accessLabel}</span>
              <span className="tw:text-xs" style={{ color: T.textMuted }}>
                {accessTip}
              </span>
            </span>
          )}
        </Property>
        <Property label="Owner">
          <Plain>{ownerName(row, me)}</Plain>
        </Property>
        {agent && (
          <Property label="Made by">
            <Plain title={`${agent}, ${agentOwner(row, me)}`}>
              {agent}
              <span style={{ color: T.textMuted }}>, {agentOwner(row, me)}</span>
            </Plain>
          </Property>
        )}
        {!trashed && (
          <>
            <dt className="tw:self-start tw:text-sm" style={{ ...ROW, color: T.textMuted }}>
              Tags
            </dt>
            <dd ref={tagsRef} className="tw:min-w-0" style={{ margin: 0, minHeight: 32 }}>
              <TagsField
                key={row.id}
                value={row.my_tags ?? []}
                tagCounts={tagCounts}
                onChange={onSetTags}
              />
            </dd>
          </>
        )}
        <Property label="Data">
          <Plain>
            {dataText(row)}
            {canEdit && !trashed && row.data_mode && row.data_mode !== 'none' && (
              <>
                {' · '}
                <ButtonInline asChild>
                  <a href={`${settingsHref}#pd-data`}>Settings</a>
                </ButtonInline>
              </>
            )}
          </Plain>
        </Property>
        <Property label="Edited">
          <Plain title={edited.title}>
            {edited.label}
            {row.head_version ? (
              <span style={{ color: T.textMuted }}> · v{row.head_version}</span>
            ) : null}
          </Plain>
        </Property>
      </dl>

      <Separator orientation="horizontal" />

      <section aria-labelledby="drawer-activity" className="tw:flex tw:flex-col tw:gap-4">
        <h3
          id="drawer-activity"
          className="tw:text-xs tw:font-semibold"
          style={{ color: T.textMuted, margin: 0 }}
        >
          Activity
        </h3>
        <CommentsActivity api={api} row={row} />
        <VersionsActivity row={row} versions={versions} />
      </section>

      {canEdit && !trashed && (
        <p className="tw:text-xs" style={{ color: T.textMuted, margin: 0 }}>
          {shareable ? 'Reader counts and Ask Agnes' : 'Comment rules, reader counts and Ask Agnes'}{' '}
          are on the{' '}
          <ButtonInline asChild>
            <a href={settingsHref}>settings page</a>
          </ButtonInline>
          .
        </p>
      )}

      {shareable && (
        <Modal open={shareOpen} onOpenChange={(next) => !next && setShareOpen(false)}>
          <Modal.Content
            size="medium"
            ref={setShareEl}
            // The Modal portals to <body>; this attribute lets the SPA's theme
            // (dark mode, instance brand) reach it as it reaches other portals.
            data-agnes-spa-portal=""
            style={SHARE_DIALOG_POSITION}
            // Focus goes to the people search once it has loaded (above).
            onOpenAutoFocus={(event) => event.preventDefault()}
            onInteractOutside={(event) => {
              // A sharing change shows a toast with Undo: using it must not
              // close the dialog the change was made in.
              const target = event.target as Element | null
              if (target?.closest('[data-sonner-toaster]')) event.preventDefault()
            }}
            onEscapeKeyDown={(event) => {
              // Escape belongs to an open confirmation first. The Modal stops
              // the key from reaching the confirmation's own listener, so hand
              // it over: a click on its backdrop is its dismiss.
              const confirm = shareEl?.querySelector<HTMLElement>('.modal-backdrop.is-open')
              if (!confirm) return
              event.preventDefault()
              confirm.click()
            }}
          >
            <Modal.Header>Share “{row.title || 'Untitled artifact'}”</Modal.Header>
            <Modal.Body>
              <DialogHost host={shareEl}>
                <div ref={sharingRef} className="tw:flex tw:flex-col tw:gap-6">
                  <ArtifactSharing
                    key={row.id}
                    api={api}
                    row={row}
                    me={me}
                    onChanged={onSharingChanged}
                    inlineUndo
                  />
                  {canEdit && <CommentRule row={row} patching={patching} onPatch={onPatch} />}
                </div>
              </DialogHost>
            </Modal.Body>
            <Modal.Footer>
              <Button
                type="button"
                variant="primary"
                size="small"
                onClick={() => setShareOpen(false)}
              >
                Done
              </Button>
            </Modal.Footer>
          </Modal.Content>
        </Modal>
      )}
    </div>
  )
}
