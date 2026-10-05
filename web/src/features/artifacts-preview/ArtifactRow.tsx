import { Button, ButtonInline } from '@keboola/design'
import { Fragment, useState, type CSSProperties, type ReactNode } from 'react'
import { accessCopy, editedText, hashIndex, initials, plural } from './format'
import { SIZES, SPACE, T, TYPE, ellipsis, rowColumns, type ColumnsMode } from './styles'
import type { AccessLabel, ArtifactRowData, RowActions } from './types'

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

const AVATAR_TONES = [
  { bg: T.agentSoft, ink: T.agentInk },
  { bg: T.infoBg, ink: T.infoInk },
  { bg: T.successBg, ink: T.successInk },
] as const

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      width={14}
      height={14}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      style={{ flexShrink: 0 }}
    >
      {children}
    </svg>
  )
}

function AccessIcon({ label }: { label: AccessLabel | null | undefined }) {
  switch (label) {
    case 'only_owner':
      return (
        <Icon>
          <rect x="3" y="7" width="10" height="7" rx="1.5" />
          <path d="M5 7V5a3 3 0 0 1 6 0v2" />
        </Icon>
      )
    case 'selected':
      return (
        <Icon>
          <circle cx="6" cy="5.5" r="2.25" />
          <path d="M1.75 13.5c0-2.2 1.9-3.75 4.25-3.75s4.25 1.55 4.25 3.75" />
          <path d="M10.5 3.5a2.25 2.25 0 0 1 0 4M12 10c1.4.5 2.25 1.7 2.25 3.5" />
        </Icon>
      )
    case 'everyone':
      return (
        <Icon>
          <circle cx="8" cy="8" r="6" />
          <path d="M2 8h12M8 2c1.7 1.7 2.5 3.7 2.5 6S9.7 12.3 8 14M8 2C6.3 3.7 5.5 5.7 5.5 8s.8 4.3 2.5 6" />
        </Icon>
      )
    case 'public':
      return (
        <Icon>
          <path d="M6.75 9.25a2.5 2.5 0 0 0 3.5 0l2.5-2.5a2.5 2.5 0 0 0-3.5-3.5l-.75.75" />
          <path d="M9.25 6.75a2.5 2.5 0 0 0-3.5 0l-2.5 2.5a2.5 2.5 0 0 0 3.5 3.5l.75-.75" />
        </Icon>
      )
    default:
      return null
  }
}

function WatchIcon({ on }: { on: boolean }) {
  return (
    <Icon>
      <path d="M2 8s2.25-4.5 6-4.5S14 8 14 8s-2.25 4.5-6 4.5S2 8 2 8Z" />
      <circle cx="8" cy="8" r="1.75" fill={on ? 'currentColor' : 'none'} />
    </Icon>
  )
}

function CopyIcon() {
  return (
    <Icon>
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.5" />
      <path d="M10.5 3.5v-.25A1.25 1.25 0 0 0 9.25 2h-6A1.25 1.25 0 0 0 2 3.25v6A1.25 1.25 0 0 0 3.25 10.5h.25" />
    </Icon>
  )
}

function OpenIcon() {
  return (
    <Icon>
      <path d="M9 2.5h4.5V7M13.5 2.5 7.5 8.5M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3" />
    </Icon>
  )
}

const chipBase: CSSProperties = {
  ...TYPE.meta,
  display: 'inline-flex',
  alignItems: 'center',
  flexShrink: 0,
  height: 20,
  padding: `0 ${SPACE.sm - 2}px`,
  borderRadius: T.radiusPill,
  whiteSpace: 'nowrap',
}

function Chip({ bg, ink, children }: { bg: string; ink: string; children: ReactNode }) {
  return <span style={{ ...chipBase, background: bg, color: ink }}>{children}</span>
}

function Avatar({ row }: { row: ArtifactRowData }) {
  const tone = AVATAR_TONES[hashIndex(row.owner_user_id ?? row.owner_email ?? '', 3)]!
  return (
    <span
      aria-hidden="true"
      style={{
        width: SIZES.avatar,
        height: SIZES.avatar,
        borderRadius: '50%',
        flexShrink: 0,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        fontSize: 10,
        lineHeight: '10px',
        fontWeight: 600,
        background: tone.bg,
        color: tone.ink,
      }}
    >
      {initials(row.owner_name || row.owner_email)}
    </span>
  )
}

const actionButtonStyle: CSSProperties = {
  width: SIZES.avatar,
  height: SIZES.avatar,
  minWidth: SIZES.avatar,
  padding: 0,
  color: T.textSecondary,
}

interface RowProps {
  row: ArtifactRowData
  columns: ColumnsMode
  selected: boolean
  currentUserId: string | null
  actions: RowActions
  rowRef?: (el: HTMLElement | null) => void
}

export function ArtifactRow({ row, columns, selected, currentUserId, actions, rowRef }: RowProps) {
  const [hovered, setHovered] = useState(false)
  const [focusWithin, setFocusWithin] = useState(false)
  const full = columns === 'full'
  const mine = currentUserId !== null && row.owner_user_id === currentUserId
  const title = row.title || 'Untitled'
  const topics = (row.head_topics ?? []).slice(0, 2)
  const open = row.open_comments ?? 0
  const live = Boolean(row.data_mode) && row.data_mode !== 'none'
  const agent = row.created_by_agent_name
  const hasMeta = topics.length > 0 || live || open > 0 || Boolean(agent)
  const revealed = full && (hovered || focusWithin)
  const ownerLabel = mine ? 'You' : row.owner_name || row.owner_email || '—'
  const publicLink = row.access_label === 'public'
  const watchLabel = `${row.i_watch ? 'Unwatch' : 'Watch'} ${title}`
  const copyLabel = `Copy link to ${title}`
  const openLabel = `Open ${title}`

  return (
    <li
      ref={rowRef}
      data-row-id={row.id}
      aria-current={selected ? 'true' : undefined}
      onClick={() => actions.onSelect(row.id)}
      onDoubleClick={() => actions.onOpen(row)}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocusWithin(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocusWithin(false)
      }}
      style={{
        ...rowColumns(columns),
        alignItems: 'center',
        listStyle: 'none',
        minWidth: 0,
        padding: `${SPACE.md}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.borderLight}`,
        background: selected ? T.primaryLight : hovered ? T.surfaceDim : 'transparent',
        cursor: 'pointer',
      }}
    >
      <div style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
        <ButtonInline
          type="button"
          title={title}
          onClick={(e) => {
            e.stopPropagation()
            actions.onSelect(row.id)
          }}
          style={{
            ...TYPE.title,
            ...ellipsis,
            display: 'block',
            maxWidth: '100%',
            textAlign: 'left',
            textDecoration: 'none',
          }}
        >
          {title}
        </ButtonInline>
        {row.search_snippet ? (
          <div style={{ ...TYPE.body, ...ellipsis }}>
            <span style={{ ...TYPE.meta, marginRight: SPACE.xs }}>Matched:</span>
            <Snippet html={row.search_snippet} />
          </div>
        ) : (
          row.head_summary && <div style={{ ...TYPE.body, ...ellipsis }}>{row.head_summary}</div>
        )}
        {hasMeta && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: SPACE.sm - 2,
              marginTop: SPACE.xs,
              minWidth: 0,
              overflow: 'hidden',
            }}
          >
            {topics.map((topic) => (
              <Button
                key={topic}
                type="button"
                variant="invisible"
                aria-label={`Filter by topic ${topic}`}
                title={`Filter by topic ${topic}`}
                onClick={(e) => {
                  e.stopPropagation()
                  actions.onTopic(topic)
                }}
                onDoubleClick={(e) => e.stopPropagation()}
                style={{
                  ...chipBase,
                  minWidth: 0,
                  fontWeight: 400,
                  border: `1px solid ${T.borderLight}`,
                  color: T.textSecondary,
                  background: 'transparent',
                }}
              >
                #{topic}
              </Button>
            ))}
            {live && (
              <Chip bg={T.successBg} ink={T.successInk}>
                Live data
              </Chip>
            )}
            {open > 0 && (
              <Chip bg={T.infoBg} ink={T.infoInk}>
                {plural(open, 'comment')}
              </Chip>
            )}
            {agent && (
              <Chip bg={T.agentSoft} ink={T.agentInk}>
                ✦ {agent}
              </Chip>
            )}
          </div>
        )}
      </div>
      {full && (
        <>
          <div style={{ display: 'flex', alignItems: 'center', gap: SPACE.sm, minWidth: 0 }}>
            <Avatar row={row} />
            <span style={{ ...TYPE.body, ...ellipsis, color: T.text }}>{ownerLabel}</span>
          </div>
          <div
            style={{
              ...TYPE.body,
              display: 'flex',
              alignItems: 'center',
              gap: SPACE.xs + 2,
              minWidth: 0,
              ...(publicLink ? { color: T.warnInk, fontWeight: 600 } : null),
            }}
          >
            <AccessIcon label={row.access_label} />
            <span style={ellipsis}>{accessCopy(row.access_label, mine)}</span>
          </div>
        </>
      )}
      <div style={{ position: 'relative', minWidth: 0, height: SIZES.avatar }}>
        <div
          style={{
            ...TYPE.meta,
            ...ellipsis,
            lineHeight: `${SIZES.avatar}px`,
            visibility: revealed ? 'hidden' : 'visible',
          }}
        >
          {editedText(row.updated_at)}
        </div>
        {full && (
          <div
            data-revealed={revealed ? 'true' : 'false'}
            onClick={(e) => e.stopPropagation()}
            onDoubleClick={(e) => e.stopPropagation()}
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              alignItems: 'center',
              gap: SPACE.xs,
              opacity: revealed ? 1 : 0,
              pointerEvents: revealed ? 'auto' : 'none',
            }}
          >
            <Button
              type="button"
              variant="invisible"
              size="icon-xs"
              aria-label={watchLabel}
              title={watchLabel}
              style={actionButtonStyle}
              onClick={() => actions.onWatch(row)}
            >
              <WatchIcon on={Boolean(row.i_watch)} />
            </Button>
            <Button
              type="button"
              variant="invisible"
              size="icon-xs"
              aria-label={copyLabel}
              title={copyLabel}
              style={actionButtonStyle}
              onClick={() => actions.onCopyLink(row)}
            >
              <CopyIcon />
            </Button>
            {row.url && (
              <Button
                type="button"
                variant="invisible"
                size="icon-xs"
                aria-label={openLabel}
                title={openLabel}
                style={actionButtonStyle}
                onClick={() => actions.onOpen(row)}
              >
                <OpenIcon />
              </Button>
            )}
          </div>
        )}
      </div>
    </li>
  )
}
