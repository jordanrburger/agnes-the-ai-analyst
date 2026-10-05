import {
  Button,
  ButtonInline,
  DropdownMenu,
  Separator,
  StatusDot,
  Switch,
  TextInput,
  ToggleGroup,
} from '@keboola/design'
import {
  Copy,
  EllipsisIcon,
  ExternalLink,
  Eye,
  Globe,
  Link as LinkIcon,
  Lock,
  MessageSquare,
  Pencil,
  Users,
  X,
} from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { plural } from '../artifacts-preview/format'
import { T } from '../artifacts-preview/styles'
import type { ArtifactPatch, ArtifactRowData } from '../artifacts-preview/types'
import { KEYS, type FiltersApi } from './api'
import { ArtifactSharing, ReaderAccess } from './ArtifactSharing'
import { dateText, isMine, ownerName, type FocusRequest } from './columns'
import type { TagCount } from './Places'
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

export function accessSummary(
  row: ArtifactRowData,
  me: string | null,
): { label: string; icon: ReactNode } {
  if (row.visibility === 'public')
    return {
      label: row.has_password ? 'Public link with password' : 'Public link',
      icon: <Globe aria-hidden size={14} />,
    }
  if (row.instance_audience === 'everyone' || row.access_label === 'everyone')
    return { label: 'Everyone signed in', icon: <Users aria-hidden size={14} /> }
  if (row.access_label === 'only_owner')
    return {
      label: isMine(row, me) ? 'Only you' : 'Only the owner',
      icon: <Lock aria-hidden size={14} />,
    }
  return { label: 'Selected people', icon: <Lock aria-hidden size={14} /> }
}

export function readersText(row: ArtifactRowData): string {
  if (row.readership_enabled !== true) return 'Not counted'
  if (row.opens_total == null) return 'Counting opens'
  const people = row.opens_unique ?? 0
  return `${plural(row.opens_total, 'open')} by ${people} ${people === 1 ? 'person' : 'people'}`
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
  onSetStatus,
}: {
  row: ArtifactRowData
  canEdit: boolean
  onSetStatus: (status: 'final' | 'draft') => void
}) {
  const trashed = row.status === 'trashed'
  if (canEdit && !trashed)
    return (
      <ToggleGroup
        type="single"
        size="small"
        aria-label="Status"
        value={row.status === 'final' ? 'final' : 'draft'}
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

function Settings({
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
    <Section id="drawer-settings" title="Settings">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <Switch
          size="small"
          position="end"
          checked={row.comments_open !== false}
          disabled={patching}
          description="Everyone who can open it can leave comments."
          onCheckedChange={(next) => onPatch({ comments_open: next })}
        >
          Comments
        </Switch>
        <Switch
          size="small"
          position="end"
          checked={row.comments_visible !== false}
          disabled={patching}
          description="When off, only you and editors see the comments."
          onCheckedChange={(next) => onPatch({ comments_visible: next })}
        >
          Comments visible to readers
        </Switch>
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

function Activity({ row, versions }: { row: ArtifactRowData; versions?: DrawerVersion[] }) {
  const comments = row.open_comments ?? 0
  return (
    <Section id="drawer-activity" title="Activity">
      <span
        className="tw:flex tw:items-center tw:gap-2 tw:text-sm"
        style={{ color: comments ? T.text : T.textMuted }}
      >
        <MessageSquare aria-hidden size={14} />
        {comments === 0 ? 'No open comments' : plural(comments, 'open comment')}
        {comments > 0 && row.review_url && (
          <ButtonInline asChild>
            <a href={row.review_url} target="_blank" rel="noopener noreferrer">
              Review
            </a>
          </ButtonInline>
        )}
      </span>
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
  const access = accessSummary(row, me)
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
  const showSharing = () => {
    sharingRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    sharingRef.current
      ?.querySelector<HTMLInputElement>('input[role="combobox"]')
      ?.focus({ preventScroll: true })
  }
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
        <div className="tw:flex tw:items-center tw:justify-between tw:gap-2">
          <span className="tw:text-xs" style={{ color: T.textMuted }}>
            {row.head_version ? `v${row.head_version} · ` : ''}
            <span title={edited.title}>Edited {edited.label.toLowerCase()}</span>
          </span>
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
        <Title row={row} canEdit={canEdit && !trashed} onRename={onRename} />
        {row.head_summary && (
          <p
            className="tw:line-clamp-2 tw:text-sm"
            title={row.head_summary}
            style={{ color: T.textSecondary, margin: 0 }}
          >
            {row.head_summary}
          </p>
        )}
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {row.url && !trashed && (
            <Button asChild variant="primary" size="small">
              <a href={row.url} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden size={14} />
                Open
              </a>
            </Button>
          )}
          {row.url && !trashed && (
            <Button type="button" variant="outline" size="small" onClick={onCopyLink}>
              <Copy aria-hidden size={14} />
              Copy link
            </Button>
          )}
          {!trashed && (
            <Button
              type="button"
              variant="outline"
              size="small"
              aria-pressed={watching}
              disabled={busy}
              onClick={onWatch}
              style={watching ? { color: T.primary, borderColor: T.primary } : undefined}
            >
              <Eye aria-hidden size={14} />
              {watching ? 'Watching' : 'Watch'}
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenu.Trigger asChild>
              <Button type="button" variant="invisible" size="small" aria-label="More actions">
                <EllipsisIcon aria-hidden size={16} />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end">
              <DropdownMenu.Item asChild>
                <a href={settingsHref}>Open full settings</a>
              </DropdownMenu.Item>
              {canEdit && trashed && (
                <DropdownMenu.Item onSelect={onRestore}>Restore</DropdownMenu.Item>
              )}
              {canEdit && !trashed && (
                <DropdownMenu.Item onSelect={onTrash}>Move to trash</DropdownMenu.Item>
              )}
            </DropdownMenu.Content>
          </DropdownMenu>
        </div>
      </div>

      <Separator orientation="horizontal" />

      <dl aria-label="Properties" style={PROPERTY_GRID}>
        <Property label="Status">
          <StatusValue row={row} canEdit={canEdit} onSetStatus={onSetStatus} />
        </Property>
        <Property label="Owner">{ownerName(row, me)}</Property>
        {agent && (
          <Property label="Made by">
            {agent}
            <span style={{ color: T.textMuted }}>
              {isMine(row, me) ? ', your agent' : `, ${ownerName(row, me)}’s agent`}
            </span>
          </Property>
        )}
        <Property label="Access">
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-2">
            <span
              className="tw:inline-flex tw:items-center tw:gap-1.5"
              style={{ color: row.visibility === 'public' ? T.warnInk : T.text }}
            >
              {access.icon}
              {access.label}
            </span>
            {canShare && !trashed && (
              <ButtonInline type="button" onClick={showSharing}>
                Manage
              </ButtonInline>
            )}
          </span>
        </Property>
        <Property label="Data">
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-2">
            {dataText(row)}
            {canEdit && row.data_mode && row.data_mode !== 'none' && (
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
              <TagsField value={row.my_tags ?? []} tagCounts={tagCounts} onChange={onSetTags} />
            </dd>
          </>
        )}
      </dl>

      <Separator orientation="horizontal" />

      <section
        ref={sharingRef}
        aria-label={canShare ? 'Sharing' : 'Who has access'}
        className="tw:flex tw:flex-col tw:gap-3"
        style={{ scrollMarginTop: 'var(--space-4)' }}
      >
        <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
          {canShare ? 'Sharing' : 'Who has access'}
        </h3>
        {canShare ? (
          <ArtifactSharing key={row.id} api={api} row={row} me={me} onChanged={onSharingChanged} />
        ) : (
          <ReaderAccess row={row} me={me} groups={groups.data ?? []} />
        )}
      </section>

      {canEdit && !trashed && (
        <>
          <Separator orientation="horizontal" />
          <Settings row={row} patching={patching} onPatch={onPatch} />
        </>
      )}

      <Separator orientation="horizontal" />

      <Activity row={row} versions={versions} />

      <a
        href={settingsHref}
        className="tw:inline-flex tw:items-center tw:gap-1.5 tw:text-sm"
        style={{ color: T.link }}
      >
        <LinkIcon aria-hidden size={14} />
        {canEdit
          ? 'Live data, presentation, reminders and webhooks'
          : 'Every version, comment and detail'}
      </a>
    </div>
  )
}
