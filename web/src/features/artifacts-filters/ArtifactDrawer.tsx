import { Badge, Button, DropdownMenu, StatusDot, TextInput, ToggleGroup } from '@keboola/design'
import { Copy, EllipsisIcon, ExternalLink, Eye, Pencil, X } from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { FactList } from '../../patterns'
import { accessCopy } from '../artifacts-preview/format'
import { T } from '../artifacts-preview/styles'
import type { ArtifactRowData } from '../artifacts-preview/types'
import { dateText, isMine, ownerName, type DetailsFocus } from './columns'

export interface DrawerVersion {
  number: number
  note?: string | null
  finalized_at?: string | null
  reserved_at?: string | null
}

export interface ArtifactDrawerProps {
  row: ArtifactRowData
  me: string | null
  focus?: DetailsFocus
  versions?: DrawerVersion[]
  myTags: readonly string[]
  settingsHref: string
  shareHref: string
  busy: boolean
  inSheet?: boolean
  onClose: () => void
  onWatch: () => void
  onCopyLink: () => void
  onRename: (title: string) => void
  onSetStatus: (status: 'final' | 'draft') => void
  onAddTag: (tag: string) => void
  onRemoveTag: (tag: string) => void
  onTrash: () => void
  onRestore: () => void
}

function Section({ title, children, id }: { title: string; children: ReactNode; id?: string }) {
  return (
    <section aria-labelledby={id} className="tw:flex tw:flex-col tw:gap-2">
      <h3
        id={id}
        className="tw:text-xs tw:font-semibold tw:tracking-wide tw:uppercase"
        style={{ color: T.textMuted, margin: 0 }}
      >
        {title}
      </h3>
      {children}
    </section>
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
        className="tw:flex tw:items-center tw:gap-2"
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
    <div className="tw:flex tw:items-start tw:gap-1">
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

function TagsEditor({
  row,
  myTags,
  focus,
  onAddTag,
  onRemoveTag,
}: {
  row: ArtifactRowData
  myTags: readonly string[]
  focus?: DetailsFocus
  onAddTag: (tag: string) => void
  onRemoveTag: (tag: string) => void
}) {
  const [draft, setDraft] = useState('')
  const input = useRef<HTMLInputElement | null>(null)
  const tags = row.my_tags ?? []
  useEffect(() => {
    if (focus === 'tags') input.current?.focus()
  }, [focus, row.id])
  const suggestions = myTags.filter((t) => !tags.includes(t)).slice(0, 6)
  const add = (value: string) => {
    const tag = value.trim().toLowerCase()
    if (tag && !tags.includes(tag)) onAddTag(tag)
    setDraft('')
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {tags.length > 0 ? (
        <span className="tw:flex tw:flex-wrap tw:gap-1.5">
          {tags.map((tag) => (
            <Badge key={tag} variant="tag" color="gray-inverse">
              <span className="tw:flex tw:items-center tw:gap-1">
                {tag}
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  aria-label={`Remove tag ${tag}`}
                  onClick={() => onRemoveTag(tag)}
                >
                  <X aria-hidden size={12} />
                </Button>
              </span>
            </Badge>
          ))}
        </span>
      ) : (
        <span className="tw:text-sm" style={{ color: T.textMuted }}>
          No tags yet. Only you see your tags.
        </span>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault()
          add(draft)
        }}
      >
        <TextInput
          ref={input}
          aria-label="Add a tag"
          placeholder="Add a tag and press Enter"
          value={draft}
          onValueChange={setDraft}
        />
      </form>
      {suggestions.length > 0 && (
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1.5 tw:text-xs">
          <span style={{ color: T.textMuted }}>Your tags:</span>
          {suggestions.map((tag) => (
            <Button
              key={tag}
              type="button"
              variant="outline"
              size="small"
              onClick={() => onAddTag(tag)}
            >
              + {tag}
            </Button>
          ))}
        </span>
      )}
    </div>
  )
}

export function ArtifactDrawer({
  row,
  me,
  focus,
  versions,
  myTags,
  settingsHref,
  shareHref,
  busy,
  inSheet = false,
  onClose,
  onWatch,
  onCopyLink,
  onRename,
  onSetStatus,
  onAddTag,
  onRemoveTag,
  onTrash,
  onRestore,
}: ArtifactDrawerProps) {
  const canEdit = row.capabilities?.edit === true
  const canShare = row.capabilities?.share === true
  const trashed = row.status === 'trashed'
  const watching = row.i_watch === true
  const edited = dateText(row.updated_at)
  const created = dateText(row.created_at)
  const agent = row.created_by_agent_name
  const comments = row.open_comments ?? 0
  const live = row.data_mode && row.data_mode !== 'none'
  const statusLabel = trashed ? 'In trash' : row.status === 'final' ? 'Final' : 'Draft'

  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-2">
        <span
          className="tw:flex tw:items-center tw:gap-1.5 tw:text-sm"
          style={{ color: T.textMuted }}
        >
          <StatusDot
            status={trashed ? 'warning' : row.status === 'final' ? 'success' : 'neutral'}
          />
          {statusLabel}
          {row.head_version ? ` · v${row.head_version}` : ''}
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
              <a href={settingsHref}>All settings</a>
            </DropdownMenu.Item>
            {canEdit && !trashed && (
              <DropdownMenu.Item onSelect={onTrash}>Move to trash</DropdownMenu.Item>
            )}
            {canEdit && trashed && (
              <DropdownMenu.Item onSelect={onRestore}>Restore</DropdownMenu.Item>
            )}
          </DropdownMenu.Content>
        </DropdownMenu>
      </div>

      <Section title="Summary" id="drawer-summary">
        <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          {row.head_summary || 'No summary yet.'}
        </p>
      </Section>

      <Section title="Details" id="drawer-details">
        <FactList
          facts={[
            {
              label: 'Made by',
              value: agent
                ? `${agent} (${isMine(row, me) ? 'your agent' : `${ownerName(row, me)}’s agent`})`
                : ownerName(row, me),
            },
            { label: 'Edited', value: <span title={edited.title}>{edited.label}</span> },
            { label: 'Created', value: <span title={created.title}>{created.label}</span> },
            { label: 'Data', value: live ? 'Live data' : 'Static' },
            ...(typeof row.opens_total === 'number'
              ? [{ label: 'Opened', value: `${row.opens_total} times` }]
              : []),
          ]}
        />
      </Section>

      {!trashed && (
        <Section title="Your tags" id="drawer-tags">
          <TagsEditor
            row={row}
            myTags={myTags}
            focus={focus}
            onAddTag={onAddTag}
            onRemoveTag={onRemoveTag}
          />
        </Section>
      )}

      <Section title="Access" id="drawer-access">
        <span className="tw:text-sm" style={{ color: T.text }}>
          {accessCopy(row.access_label, isMine(row, me))}
        </span>
        {canShare && !trashed && (
          <span>
            <Button asChild variant="outline" size="small">
              <a href={shareHref}>Share…</a>
            </Button>
          </span>
        )}
      </Section>

      {canEdit && !trashed && (
        <Section title="Lifecycle" id="drawer-lifecycle">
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
          <span className="tw:text-sm" style={{ color: T.textMuted }}>
            {row.expires_at
              ? `The link expires ${dateText(row.expires_at).title ?? ''}.`
              : 'The link does not expire.'}{' '}
            <a href={settingsHref} style={{ color: T.link }}>
              Change expiry
            </a>
          </span>
        </Section>
      )}

      <Section title="Activity" id="drawer-activity">
        <span className="tw:text-sm" style={{ color: T.text }}>
          {comments === 0
            ? 'No open comments.'
            : `${comments} open comment${comments === 1 ? '' : 's'}.`}{' '}
          {row.review_url && (
            <a
              href={row.review_url}
              target="_blank"
              rel="noopener noreferrer"
              style={{ color: T.link }}
            >
              Review comments
            </a>
          )}
        </span>
        {versions && versions.length > 0 && (
          <ul
            className="tw:flex tw:flex-col tw:gap-1 tw:text-sm"
            style={{ margin: 0, padding: 0, listStyle: 'none' }}
          >
            {versions.slice(0, 3).map((v) => {
              const when = dateText(v.finalized_at ?? v.reserved_at)
              return (
                <li key={v.number} className="tw:flex tw:gap-2">
                  <span className="tw:font-semibold">v{v.number}</span>
                  <span title={when.title} style={{ color: T.textMuted }}>
                    {when.label}
                  </span>
                  {v.note && (
                    <span className="tw:truncate" style={{ color: T.textSecondary }}>
                      {v.note}
                    </span>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {row.versions_url && (
          <a
            href={row.versions_url}
            target="_blank"
            rel="noopener noreferrer"
            className="tw:text-sm"
            style={{ color: T.link }}
          >
            All versions
          </a>
        )}
      </Section>

      <div className="tw:pt-3" style={{ borderTop: `1px solid ${T.borderLight}` }}>
        <Button asChild variant="outline" size="small">
          <a href={settingsHref}>All settings</a>
        </Button>
      </div>
    </div>
  )
}
