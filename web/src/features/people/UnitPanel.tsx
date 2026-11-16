import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { FactList, ListRow, SidePanelSection, StateView, type Fact } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { humanError } from '../../api/errorMessages'
import { pluralize } from '../../patterns/pluralize'
import { peopleApi, unitKey, type DirectoryUnit } from './api'
import { personName, unitParam, unitPathOf } from './model'
import { PersonFace } from './PeopleTable'
import { UnitLinks } from './PersonFacts'

const FIRST = 5

type Gap = NonNullable<DirectoryUnit['coverage']>[number]

const GAP_WORDS: Record<string, string> = {
  agent_no_backup: 'Has no backup',
  owner_deactivated: 'Its owner is no longer active',
  no_backup: 'Has Responsibilities and no backup',
  only_holder: 'Is the only person holding',
}

export function gapLine(gap: Gap): string {
  const word = GAP_WORDS[gap.reason] ?? gap.reason
  return gap.detail ? `${word} ${gap.detail}` : word
}

export function answerTime(seconds: number | null | undefined): string | undefined {
  if (seconds === null || seconds === undefined) return undefined
  const minutes = Math.max(1, Math.round(seconds / 60))
  if (minutes < 90) return `${minutes} min`
  const hours = Math.round(minutes / 60)
  return hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`
}

export function unitSubtitle(unit: DirectoryUnit): string {
  return [
    pluralize(unit.member_count, 'person', 'people'),
    unit.agent_count ? pluralize(unit.agent_count, 'agent', 'agents') : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

function details(unit: DirectoryUnit): Fact[] {
  const facts: Fact[] = [{ label: 'People', value: String(unit.member_count) }]
  if (unit.agent_count !== null && unit.agent_count !== undefined)
    facts.push({ label: 'Agents', value: String(unit.agent_count) })
  return facts
}

function Lead({ unit, onPick }: { unit: DirectoryUnit; onPick: (email: string) => void }) {
  const lead = unit.lead
  if (!lead) return null
  const person = lead.person
  if (!person)
    return (
      <ListRow
        interactive={false}
        muted
        title={`Lead unclear: ${(lead.candidates ?? []).map((candidate) => personName(candidate)).join(', ')}`}
      />
    )
  return (
    <ListRow
      size="large"
      mark={<PersonFace person={person} size={32} />}
      title={personName(person)}
      sub="Leads this unit"
      tooltip={lead.why}
      onClick={() => onPick(person.email)}
    />
  )
}

function Home({
  unit,
  path,
  onPick,
  onPickAgent,
  onPickUnit,
  onFilter,
  unitHref,
}: {
  unit: DirectoryUnit
  path: readonly string[]
  unitHref?: (path: readonly string[]) => string
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  onPickUnit: (path: string) => void
  onFilter: (path: string) => void
}) {
  const responsibilities = unit.responsibilities ?? []
  const agents = unit.agents ?? []
  const coverage = unit.coverage ?? []
  const owned = unit.owned ?? []
  const hiddenOwned = unit.owned_hidden_count ?? 0
  const operations = unit.operations
  const median = answerTime(operations?.median_answer_seconds)
  return (
    <>
      <SidePanelSection title="Details">
        <Lead unit={unit} onPick={onPick} />
        <FactList
          facts={[
            ...details(unit),
            ...(path.length > 1 && unitHref
              ? [
                  {
                    label: 'Part of',
                    value: <UnitLinks path={path.slice(0, -1)} hrefOf={unitHref} />,
                  },
                ]
              : []),
          ]}
          label="About this unit"
        />
      </SidePanelSection>
      {responsibilities.length > 0 && (
        <SidePanelSection
          title="Responsibilities"
          description={pluralize(unit.responsibility_count ?? responsibilities.length, 'line')}
        >
          {responsibilities.slice(0, FIRST).map((item) => (
            <ListRow
              key={`${item.person.email}:${item.text}`}
              size="large"
              mark={<PersonFace person={item.person} size={32} />}
              title={item.text}
              sub={personName(item.person)}
              onClick={() => onPick(item.person.email)}
            />
          ))}
          {(unit.responsibility_count ?? 0) > FIRST && (
            <ListRow
              interactive={false}
              muted
              title={`${pluralize((unit.responsibility_count ?? 0) - FIRST, 'more line')}`}
            />
          )}
        </SidePanelSection>
      )}
      {operations && (
        <SidePanelSection
          title="Operations"
          description="Agent questions to the unit's people, last 7 days"
        >
          <FactList
            facts={[
              { label: 'Questions', value: String(operations.questions) },
              { label: 'People asked', value: String(operations.people_asked) },
              ...(median ? [{ label: 'Median answer time', value: median }] : []),
            ]}
            label="Operations of this unit"
          />
        </SidePanelSection>
      )}
      <SidePanelSection title="Coverage gaps">
        {coverage.length === 0 ? (
          <ListRow interactive={false} muted title="No gaps found." />
        ) : (
          coverage.slice(0, FIRST).map((gap) => {
            const person = gap.person
            const agent = gap.agent
            return (
              <ListRow
                key={`${gap.reason}:${agent?.id ?? person?.email}`}
                size="large"
                mark={
                  agent ? (
                    <AgentAvatar seed={agent.id} size={32} />
                  ) : person ? (
                    <PersonFace person={person} size={32} />
                  ) : undefined
                }
                title={agent ? agent.name : person ? personName(person) : ''}
                sub={gapLine(gap)}
                onClick={() => (agent ? onPickAgent(agent.id) : person && onPick(person.email))}
              />
            )
          })
        )}
        {coverage.length > FIRST && (
          <ListRow
            interactive={false}
            muted
            title={pluralize(coverage.length - FIRST, 'more gap')}
          />
        )}
      </SidePanelSection>
      {(unit.sub_units.length > 0 || unit.direct_members.length > 0 || agents.length > 0) && (
        <SidePanelSection title="People and agents">
          {unit.sub_units.map((sub) => (
            <ListRow
              key={`unit:${sub}`}
              title={sub}
              sub="Sub-unit"
              onClick={() => onPickUnit(unitParam([...path, sub]))}
            />
          ))}
          {unit.direct_members.slice(0, FIRST).map((member) => (
            <ListRow
              key={member.email}
              size="large"
              mark={<PersonFace person={member} size={32} />}
              title={personName(member)}
              sub={member.title ?? undefined}
              onClick={() => onPick(member.email)}
            />
          ))}
          {unit.direct_members.length > FIRST && (
            <ListRow
              interactive={false}
              muted
              title={pluralize(unit.direct_members.length - FIRST, 'more person', 'more people')}
            />
          )}
          {agents.slice(0, FIRST).map((agent) => (
            <ListRow
              key={agent.id}
              size="large"
              mark={<AgentAvatar seed={agent.id} size={32} />}
              title={agent.name}
              sub={agent.owner ? `Agent of ${personName(agent.owner)}` : 'Agent'}
              onClick={() => onPickAgent(agent.id)}
            />
          ))}
          {agents.length > FIRST && (
            <ListRow
              interactive={false}
              muted
              title={pluralize(agents.length - FIRST, 'more agent')}
            />
          )}
        </SidePanelSection>
      )}
      {(owned.length > 0 || hiddenOwned > 0) && (
        <SidePanelSection title="Owned">
          {owned.slice(0, FIRST).map((item) => (
            <ListRow
              key={`${item.kind}:${item.id}`}
              title={item.name}
              sub={item.kind.replace('_', ' ')}
              href={item.href ?? undefined}
              interactive={Boolean(item.href)}
            />
          ))}
          {owned.length > FIRST && (
            <ListRow
              interactive={false}
              muted
              title={pluralize(owned.length - FIRST, 'more item')}
            />
          )}
          {hiddenOwned > 0 && (
            <ListRow
              interactive={false}
              muted
              title={`${pluralize(hiddenOwned, 'more item')} you may not open`}
            />
          )}
        </SidePanelSection>
      )}
      <SidePanelSection title="Next">
        <Button variant="primary" onClick={() => onFilter(unitParam(path))}>
          Filter by this unit
        </Button>
      </SidePanelSection>
    </>
  )
}

export function UnitPanel({
  unit,
  onPick,
  onPickAgent,
  onPickUnit,
  onFilter,
  unitHref,
}: {
  unit: string
  unitHref?: (path: readonly string[]) => string
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  onPickUnit: (path: string) => void
  onFilter: (path: string) => void
}) {
  const query = useQuery({ queryKey: unitKey(unit), queryFn: () => peopleApi.unit(unit) })
  if (query.isPending) return <StateView state="loading" message="Loading the unit" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message={`This unit could not be loaded. ${humanError(query.error)}`}
        action={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    )
  return (
    <Home
      unit={query.data}
      path={query.data.unit_path.length > 0 ? query.data.unit_path : unitPathOf(unit)}
      onPick={onPick}
      onPickAgent={onPickAgent}
      onPickUnit={onPickUnit}
      onFilter={onFilter}
      unitHref={unitHref}
    />
  )
}
