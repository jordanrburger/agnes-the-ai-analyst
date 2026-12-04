import { useBrand } from '../../../brand'
import { AppLink } from '../../../patterns/AppLink'
import { StatusMark } from '../../../patterns/StatusMark'
import { personLabel } from '../../../patterns/personLabel'
import { personHref } from '../detail/hrefs'
import { CopyIdButton } from './CopyButton'
import type { AgentRef, PersonRef } from './types'

const ROW = 'tw:inline-flex tw:items-center tw:gap-1 tw:whitespace-nowrap'
const STACK = 'tw:inline-flex tw:flex-col tw:items-start'
const MUTED = 'tw:text-muted-foreground'

export function agentLabel(agent: AgentRef): string {
  if (agent.deleted) return `Deleted agent · ${agent.id}`
  return agent.name || agent.id
}

export interface PersonNameProps {
  person: PersonRef | null | undefined
  automatic?: boolean
  detail?: boolean
}

export function PersonName({ person, automatic = false, detail = false }: PersonNameProps) {
  const brand = useBrand()
  if (automatic && !person) return <span>{brand.full} (automatic)</span>
  if (!person) return <span className={MUTED}>Nobody</span>
  const secondary = detail && !person.deleted && person.name && person.email ? person.email : null
  const row = (
    <span className={ROW} data-person-id={person.id} title={person.deleted ? person.id : undefined}>
      {person.deleted ? (
        <StatusMark tone="unavailable" label={personLabel(person)} />
      ) : (
        <AppLink href={personHref(person.id)} title={person.email ?? undefined}>
          {personLabel(person)}
        </AppLink>
      )}
      <CopyIdButton value={person.id} />
    </span>
  )
  if (!secondary) return row
  return (
    <span className={STACK}>
      {row}
      <span className={`${MUTED} tw:text-sm tw:break-all`}>{secondary}</span>
    </span>
  )
}

export interface AgentNameProps {
  agent: AgentRef | null | undefined
}

export function AgentName({ agent }: AgentNameProps) {
  if (!agent) return <span className={MUTED}>No agent</span>
  return (
    <span className={ROW} data-agent-id={agent.id}>
      {agent.deleted ? (
        <StatusMark tone="unavailable" label={agentLabel(agent)} />
      ) : (
        <span>{agentLabel(agent)}</span>
      )}
      <CopyIdButton value={agent.id} />
    </span>
  )
}
