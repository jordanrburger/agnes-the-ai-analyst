import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { AppLink, ListRow, SidePanelSection, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { humanError } from '../../api/errorMessages'
import { ProseBlock } from '../../patterns/ProseView'
import { agentKey, peopleApi } from './api'
import { agentHref, askHref, personName, type AgentBrief } from './model'
import { PersonFace } from './PeopleTable'

const FIRST = 3

function AgentRow({
  agent,
  role,
  onPickAgent,
}: {
  agent: { id: string; name: string }
  role?: string
  onPickAgent: (id: string) => void
}) {
  return (
    <ListRow
      size="large"
      mark={<AgentAvatar seed={agent.id} size={32} />}
      title={agent.name}
      sub={role}
      onClick={() => onPickAgent(agent.id)}
    />
  )
}

function Facts({
  agent,
  onPick,
  onPickAgent,
}: {
  agent: AgentBrief
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
}) {
  const place = agent.accountability ?? {}
  const owner = place.owner
  const children = place.children ?? []
  const responsibilities = agent.responsibilities ?? []
  const unit = place.unit_path?.join(' / ')
  return (
    <>
      {agent.description && (
        <SidePanelSection title="About">
          <ProseBlock source={agent.description} />
        </SidePanelSection>
      )}
      <SidePanelSection title="Place" description={unit ? `In ${unit}` : undefined}>
        {owner && (
          <ListRow
            size="large"
            mark={<PersonFace person={{ name: owner.name, email: owner.email }} size={32} />}
            title={personName(owner)}
            sub="Answers for it"
            onClick={() => onPick(owner.email)}
          />
        )}
        {place.parent && (
          <AgentRow agent={place.parent} role="Sits under" onPickAgent={onPickAgent} />
        )}
        {place.leads_unit && (
          <ListRow interactive={false} title={place.leads_unit.name} sub="Leads this unit" />
        )}
        {children.slice(0, FIRST).map((child) => (
          <AgentRow key={child.id} agent={child} role="Under it" onPickAgent={onPickAgent} />
        ))}
        {!owner && !place.parent && (
          <ListRow interactive={false} muted title="Nobody in the directory answers for it." />
        )}
      </SidePanelSection>
      {responsibilities.length > 0 && (
        <SidePanelSection title="Responsibilities">
          {responsibilities.slice(0, FIRST).map((item) => (
            <ListRow key={item.text} interactive={false} title={item.text} />
          ))}
        </SidePanelSection>
      )}
      <SidePanelSection title="Next">
        <Button asChild variant="primary">
          <AppLink href={agentHref(agent.id)}>Open agent</AppLink>
        </Button>
        <Button asChild variant="secondary">
          <AppLink href={askHref(agent)}>{`Ask ${agent.name}`}</AppLink>
        </Button>
      </SidePanelSection>
    </>
  )
}

export function AgentPanel({
  id,
  onPick,
  onPickAgent,
}: {
  id: string
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
}) {
  const query = useQuery({ queryKey: agentKey(id), queryFn: () => peopleApi.agent(id) })
  if (query.isPending) return <StateView state="loading" message="Loading the agent" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message={`This agent could not be loaded. ${humanError(query.error)}`}
        action={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    )
  return <Facts agent={query.data} onPick={onPick} onPickAgent={onPickAgent} />
}
