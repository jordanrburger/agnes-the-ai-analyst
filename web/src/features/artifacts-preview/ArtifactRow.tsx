import { Badge, Button, ButtonInline } from '@keboola/design'
import { Fragment } from 'react'
import { accessCopy, editedText, plural } from './format'
import type { ArtifactRowData } from './types'

export const ROW_GRID = 'tw:grid tw:items-start tw:gap-x-4'
export function rowColumns(compact: boolean) {
  return { gridTemplateColumns: compact ? 'minmax(0,1fr) 90px' : 'minmax(0,1fr) 140px 130px 90px' }
}
const MUTED = { color: 'var(--ds-text-secondary)' }

const ENTITIES: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#x27;': "'",
  '&#39;': "'",
}

function decode(text: string): string {
  return text.replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, (m) => ENTITIES[m] ?? m)
}

export function Snippet({ html }: { html: string }) {
  const parts = html.split(/(<mark>.*?<\/mark>)/s)
  return (
    <>
      {parts.map((part, i) => {
        const hit = /^<mark>(.*)<\/mark>$/s.exec(part)
        return hit ? (
          <mark key={i}>{decode(hit[1] ?? '')}</mark>
        ) : (
          <Fragment key={i}>{decode(part)}</Fragment>
        )
      })}
    </>
  )
}

interface RowProps {
  row: ArtifactRowData
  currentUserId: string | null
  selected: boolean
  onSelect: (id: string) => void
  onTopic: (topic: string) => void
  onWatch: (row: ArtifactRowData) => void
  onCopyLink: (row: ArtifactRowData) => void
  compact?: boolean
}

export function ArtifactRow({
  row,
  currentUserId,
  selected,
  onSelect,
  onTopic,
  onWatch,
  onCopyLink,
  compact = false,
}: RowProps) {
  const mine = currentUserId !== null && row.owner_user_id === currentUserId
  const topics = (row.head_topics ?? []).slice(0, 2)
  const title = row.title || 'Untitled'
  const open = row.open_comments ?? 0
  const url = row.url ?? undefined
  const hasMeta =
    topics.length > 0 ||
    (row.data_mode && row.data_mode !== 'none') ||
    open > 0 ||
    Boolean(row.created_by_agent_name) ||
    row.access_label === 'public'

  return (
    <li
      className={`tw:group ${ROW_GRID} tw:border-b tw:px-3 tw:py-3`}
      style={{
        ...rowColumns(compact),
        borderColor: 'var(--ds-border-light)',
        background: selected ? 'var(--ds-surface-hover)' : undefined,
      }}
      aria-current={selected ? 'true' : undefined}
    >
      <div className="tw:min-w-0">
        <div className="tw:flex tw:items-start tw:justify-between tw:gap-2">
          <ButtonInline
            type="button"
            className="tw:line-clamp-2 tw:text-left tw:font-semibold"
            style={{ color: 'var(--ds-text)', textDecoration: 'none' }}
            onClick={() => onSelect(row.id)}
          >
            {title}
          </ButtonInline>
          {!compact && (
            <div className="tw:flex tw:shrink-0 tw:gap-1 tw:opacity-0 tw:group-hover:opacity-100 tw:group-focus-within:opacity-100">
              <Button
                type="button"
                size="small"
                variant="outline"
                aria-label={`${row.i_watch ? 'Unwatch' : 'Watch'} ${title}`}
                onClick={() => onWatch(row)}
              >
                {row.i_watch ? 'Unwatch' : 'Watch'}
              </Button>
              <Button
                type="button"
                size="small"
                variant="outline"
                aria-label={`Copy link to ${title}`}
                onClick={() => onCopyLink(row)}
              >
                Copy link
              </Button>
              {url && (
                <Button asChild size="small" variant="outline">
                  <a href={url} aria-label={`Open ${title}`}>
                    Open
                  </a>
                </Button>
              )}
            </div>
          )}
        </div>
        {row.head_summary && (
          <p className="tw:mt-0.5 tw:truncate tw:text-sm" style={MUTED}>
            {row.head_summary}
          </p>
        )}
        {row.search_snippet && (
          <p className="tw:mt-0.5 tw:truncate tw:text-sm" style={MUTED}>
            <Snippet html={row.search_snippet} />
          </p>
        )}
        {hasMeta && (
          <div className="tw:mt-2 tw:flex tw:flex-wrap tw:items-center tw:gap-1.5">
            {topics.map((topic) => (
              <Button
                key={topic}
                type="button"
                variant="invisible"
                size="small"
                aria-label={`Filter by topic ${topic}`}
                onClick={() => onTopic(topic)}
              >
                #{topic}
              </Button>
            ))}
            {row.data_mode && row.data_mode !== 'none' && (
              <Badge color="gray-inverse" variant="pill">
                Live data
              </Badge>
            )}
            {open > 0 && (
              <Badge color="gray-inverse" variant="pill">
                {plural(open, 'open comment')}
              </Badge>
            )}
            {row.created_by_agent_name && (
              <Badge color="gray-inverse" variant="pill">
                by {row.created_by_agent_name}
              </Badge>
            )}
            {row.access_label === 'public' && (
              <Badge color="orange-inverse" variant="pill">
                Public link
              </Badge>
            )}
          </div>
        )}
      </div>
      {!compact && (
        <>
          <span className="tw:truncate tw:text-sm">{row.owner_name || row.owner_email || '—'}</span>
          <span className="tw:text-sm" style={MUTED}>
            {accessCopy(row.access_label, mine)}
          </span>
        </>
      )}
      <span className="tw:text-sm" style={MUTED}>
        {editedText(row.updated_at)}
      </span>
    </li>
  )
}
