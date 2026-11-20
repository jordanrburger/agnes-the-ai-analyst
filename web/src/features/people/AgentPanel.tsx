import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { AppLink, FactList, ListRow, SidePanelSection, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { humanError } from '../../api/errorMessages'
import { ProseBlock } from '../../patterns/ProseView'
import { agentKey, peopleApi } from './api'
import { UnitLinks } from './PersonFacts'
import { agentHref, askHref, personName, type AgentBrief } from './model'
import { PersonFace } from './PeopleTable'
import { QuickFilterRows } from './QuickFilter'

const FIRST = 3

export function agentUse(agent: AgentBrief): 'yours' | 'shared' | 'none' {
  const ownership = agent.card?.ownership
  if (agent.mine || ownership?.kind === 'mine' || ownership?.kind === 'default') return 'yours'
  const shared =
    ownership?.kind === 'shared' &&
    ((ownership.via_groups?.length ?? 0) > 0 || ownership.via_everyone === true)
  return shared && agent.status === 'ready' ? 'shared' : 'none'
}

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
  isAdmin,
  onPick,
  onPickAgent,
  unitHref,
}: {
  agent: AgentBrief
  isAdmin: boolean
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  unitHref?: (path: readonly string[]) => string
}) {
  const use = agentUse(agent)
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
      <SidePanelSection title="Place" description={unit && !unitHref ? `In ${unit}` : undefined}>
        {unit && unitHref && place.unit_path && (
          <FactList
            facts={[
              { label: 'Unit', value: <UnitLinks path={place.unit_path} hrefOf={unitHref} /> },
            ]}
            label="Where it sits"
          />
        )}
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
        <QuickFilterRows
          rows={children}
          noun={{ one: 'agent', other: 'agents' }}
          searchText={(child) => child.name}
          nothingFound="No agent under it matches."
        >
          {(visible) =>
            visible.map((child) => (
              <AgentRow key={child.id} agent={child} role="Under it" onPickAgent={onPickAgent} />
            ))
          }
        </QuickFilterRows>
        {!owner && !place.parent && (
          <ListRow interactive={false} muted title="Nobody in the directory answers for it." />
        )}
      </SidePanelSection>
      {responsibilities.length > 0 && (
        <SidePanelSection title="Responsibilities">
          <QuickFilterRows
            rows={responsibilities}
            noun={{ one: 'Responsibility', other: 'Responsibilities' }}
            initialCount={FIRST}
            searchText={(item) => item.text}
            nothingFound="No Responsibility matches."
          >
            {(visible) =>
              visible.map((item) => (
                <ListRow key={item.text} interactive={false} title={item.text} />
              ))
            }
          </QuickFilterRows>
        </SidePanelSection>
      )}
      <SidePanelSection title="Next">
        {use === 'none' ? (
          <>
            <ListRow
              interactive={false}
              muted
              title={`Only ${owner ? personName(owner) : 'its owner'} and the people it is shared with can ask it.`}
            />
            {isAdmin && (
              <Button asChild variant="secondary">
                <AppLink href={`/admin/agents#agent-${encodeURIComponent(agent.id)}`}>
                  Manage in Admin
                </AppLink>
              </Button>
            )}
          </>
        ) : (
          <>
            <Button asChild variant="primary">
              <AppLink href={askHref(agent)}>{`Ask ${agent.name}`}</AppLink>
            </Button>
            <Button asChild variant="secondary">
              <AppLink href={agentHref(agent.id)}>Open agent</AppLink>
            </Button>
          </>
        )}
      </SidePanelSection>
    </>
  )
}

export function AgentPanel({
  id,
  isAdmin,
  onPick,
  onPickAgent,
  unitHref,
}: {
  id: string
  isAdmin: boolean
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  unitHref?: (path: readonly string[]) => string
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
  return (
    <Facts
      agent={query.data}
      isAdmin={isAdmin}
      onPick={onPick}
      onPickAgent={onPickAgent}
      unitHref={unitHref}
    />
  )
}
