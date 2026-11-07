import { BanIcon, HourglassIcon } from '@keboola/design/icons'
import { AppLink } from '../../patterns'
import { useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useLookNext } from '../../patterns/look'
import {
  agentDisplayName,
  agentStatus,
  agentSubtitle,
  faceState,
  isUnpublished,
  shareMarker,
  type AgentIndexRow,
  type ShareMarker,
} from './model'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export function ShareMark({ share }: { share: ShareMarker }) {
  return (
    <span className="agents-row__share" data-share={share.tone} title={share.label}>
      {share.tone === 'declined' ? (
        <BanIcon aria-hidden size={14} />
      ) : (
        <HourglassIcon aria-hidden size={14} />
      )}
      <span className="tw:sr-only">{share.label}</span>
    </span>
  )
}

export const agentListHref = (id: string) => `/agents?${new URLSearchParams({ open: id })}`

export function AgentRow({
  agent,
  brand,
  open,
  focusable,
  quiet = false,
  calm = false,
  end,
  onOpen,
}: {
  agent: AgentIndexRow
  brand: string
  open: boolean
  focusable: boolean
  quiet?: boolean
  calm?: boolean
  end?: ReactNode
  onOpen: (agent: AgentIndexRow) => void
}) {
  const lookNext = useLookNext()
  const name = agentDisplayName(agent, brand)
  const status = agentStatus(agent)
  const gone = status.key === 'paused'
  const description = agentSubtitle(agent)
  const share = shareMarker(agent)
  const nameRef = useRef<HTMLSpanElement>(null)
  const [truncated, setTruncated] = useState(false)
  const title = truncated
    ? [name, description].filter(Boolean).join(' — ')
    : (description ?? undefined)
  return (
    <AppLink
      href={agentListHref(agent.id)}
      className="agents-row"
      aria-current={open ? 'true' : undefined}
      tabIndex={focusable ? 0 : -1}
      data-agent-row={agent.id}
      data-gone={gone || undefined}
      data-quiet={quiet || undefined}
      title={title}
      onClick={(e) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
      onPointerEnter={() => {
        const el = nameRef.current
        setTruncated(Boolean(el && el.scrollWidth > el.clientWidth))
      }}
    >
      <AgentAvatar
        seed={agent.id}
        kind={agent.is_default ? 'default' : gone ? 'gone' : 'named'}
        size={lookNext ? 28 : 24}
        state={lookNext || calm ? faceState(status) : status.avatar}
        look={agent.avatar}
        flat={isUnpublished(agent) || gone}
        outline={isUnpublished(agent) && !gone}
      />
      <span ref={nameRef} className="agents-row__name">
        {name}
      </span>
      {share && !(lookNext && end) ? <ShareMark share={share} /> : null}
      {end ? <span className="agents-row__end">{end}</span> : null}
    </AppLink>
  )
}

export function onListKeys(e: KeyboardEvent<HTMLElement>) {
  const keys = ['ArrowDown', 'ArrowUp', 'Home', 'End']
  if (!keys.includes(e.key)) return
  const target = e.target as HTMLElement
  if (target.closest('input, textarea, [role="menu"], [role="dialog"]')) return
  const rows = [...e.currentTarget.querySelectorAll<HTMLElement>('[data-agent-row]')]
  if (rows.length === 0) return
  const at = rows.findIndex((r) => r === target.closest('[data-agent-row]'))
  const index =
    e.key === 'Home'
      ? 0
      : e.key === 'End'
        ? rows.length - 1
        : Math.min(rows.length - 1, Math.max(0, at + (e.key === 'ArrowDown' ? 1 : -1)))
  const next = rows[index]
  if (!next) return
  e.preventDefault()
  next.focus()
}
