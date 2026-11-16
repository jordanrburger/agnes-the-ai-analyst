import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, ListRow, SidePanelSection, StateView, type IndexAside } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { pluralize } from '../../patterns/pluralize'
import { peopleApi, personKey } from './api'
import { CorrectionDialog } from './CorrectionDialog'
import { personHref, personName, personStatusLabel, type DirectoryPerson } from './model'
import { AgentRows } from './PersonSections'
import { PersonTeam } from './PersonTeam'

const FIRST = 3

export function teamLine(person: DirectoryPerson): string {
  const agents = person.agents.length + (person.private_agent_count ?? 0)
  return [
    pluralize(person.reports.length, 'report'),
    agents > 0 ? pluralize(agents, 'agent') : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

function Facts({
  person,
  onPick,
  onStartChart,
}: {
  person: DirectoryPerson
  onPick: (email: string) => void
  onStartChart: (email: string) => void
}) {
  const status = personStatusLabel(person)
  const capabilities = person.capabilities ?? []
  const boss = person.manager?.email
  const above = useQuery({
    queryKey: personKey(boss ?? ''),
    queryFn: () => peopleApi.person(boss ?? ''),
    enabled: Boolean(boss),
  })
  const colleagues = (above.data?.reports ?? []).filter((card) => card.email !== person.email)
  const [reporting, setReporting] = useState(false)
  return (
    <>
      <SidePanelSection title="Team" description={status ?? teamLine(person)}>
        <PersonTeam person={person} colleagues={colleagues} onPick={onPick} />
      </SidePanelSection>
      {person.responsibilities.length > 0 && (
        <SidePanelSection title="Responsibilities">
          {person.responsibilities.slice(0, FIRST).map((item) => (
            <ListRow
              key={item.text}
              interactive={false}
              title={item.text}
              sub={item.note ?? undefined}
            />
          ))}
        </SidePanelSection>
      )}
      {capabilities.length > 0 && (
        <SidePanelSection title="Capabilities">
          {capabilities.slice(0, FIRST).map((item) => (
            <ListRow
              key={item.id}
              interactive={false}
              title={item.name}
              sub={item.confirmations > 0 ? `confirmed ${item.confirmations}×` : undefined}
            />
          ))}
        </SidePanelSection>
      )}
      {person.agents.length > 0 && (
        <SidePanelSection title="Agents">
          <AgentRows person={person} />
        </SidePanelSection>
      )}
      <SidePanelSection title="Next">
        <Button asChild variant="primary">
          <AppLink href={personHref(person.email)}>Open profile</AppLink>
        </Button>
        {person.in_directory && (
          <Button variant="secondary" onClick={() => onStartChart(person.email)}>
            Start chart here
          </Button>
        )}
        <Button variant="invisible" onClick={() => setReporting(true)}>
          Report a correction
        </Button>
      </SidePanelSection>
      <CorrectionDialog person={person} open={reporting} onClose={() => setReporting(false)} />
    </>
  )
}

export function PersonPanel({
  email,
  onPick,
  onStartChart,
}: {
  email: string
  onPick: (email: string) => void
  onStartChart: (email: string) => void
}) {
  const query = useQuery({ queryKey: personKey(email), queryFn: () => peopleApi.person(email) })
  if (query.isPending) return <StateView state="loading" message="Loading the person" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message={`This person could not be loaded. ${humanError(query.error)}`}
        action={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    )
  return <Facts person={query.data} onPick={onPick} onStartChart={onStartChart} />
}

export function usePersonAside({
  email,
  onClose,
  onPick,
  onStartChart,
}: {
  email: string | undefined
  onClose: () => void
  onPick: (email: string) => void
  onStartChart: (email: string) => void
}): IndexAside {
  const query = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: Boolean(email),
  })
  const person = email ? query.data : undefined
  return {
    open: Boolean(email),
    label: 'Person',
    onClose,
    title: person ? personName(person) : (email ?? 'Person'),
    subtitle: person
      ? [person.title, person.unit].filter(Boolean).join(' · ') || undefined
      : undefined,
    content: email ? (
      <PersonPanel email={email} onPick={onPick} onStartChart={onStartChart} />
    ) : null,
    focusKey: email ?? null,
  }
}
