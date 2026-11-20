import { Button } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useUrlSearchTerm } from '../../patterns/listState'
import {
  FactList,
  ListRow,
  ListSearch,
  SidePanelSection,
  StateView,
  type Fact,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { humanError } from '../../api/errorMessages'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { peopleApi, unitKey, type DirectoryUnit } from './api'
import { personName, unitParam, unitPathOf } from './model'
import { PersonFace } from './PeopleTable'
import { UnitLinks } from './PersonFacts'
import { QuickFilterRows, useSettled } from './QuickFilter'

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
  const facts: Fact[] = [{ label: 'People', value: formatNumber(unit.member_count) }]
  if (unit.agent_count !== null && unit.agent_count !== undefined)
    facts.push({ label: 'Agents', value: formatNumber(unit.agent_count) })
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

type Line = NonNullable<DirectoryUnit['responsibilities']>[number]

function lineRow(item: Line, onPick: (email: string) => void) {
  return (
    <ListRow
      key={`${item.person.email}:${item.text}`}
      size="large"
      mark={<PersonFace person={item.person} size={32} />}
      title={item.text}
      sub={personName(item.person)}
      onClick={() => onPick(item.person.email)}
    />
  )
}

function ResponsibilityLines({
  unitName,
  loaded,
  partial,
  onPick,
}: {
  unitName: string
  loaded: Line[]
  partial: boolean
  onPick: (email: string) => void
}) {
  const { term, setTerm } = useUrlSearchTerm('lines')
  const settled = useSettled(term.trim())
  const found = useQuery({
    queryKey: [...unitKey(unitName), 'responsibilities', settled],
    queryFn: () => peopleApi.unit(unitName, settled),
    enabled: partial && settled !== '',
    placeholderData: keepPreviousData,
  })
  if (!partial)
    return (
      <QuickFilterRows
        rows={loaded}
        noun={{ one: 'line', other: 'lines' }}
        initialCount={FIRST}
        searchText={(item) => [item.text, personName(item.person)]}
        nothingFound="No line matches."
      >
        {(visible) => visible.map((item) => lineRow(item, onPick))}
      </QuickFilterRows>
    )
  const rows = settled === '' ? loaded : (found.data?.responsibilities ?? [])
  return (
    <>
      <ListSearch
        count={loaded.length}
        noun={{ one: 'line', other: 'lines' }}
        value={term}
        onChange={setTerm}
        placeholder="Search all the lines"
      />
      {found.isError && settled !== '' ? (
        <StateView
          state="failed"
          message="The lines could not be searched."
          action={<Button onClick={() => void found.refetch()}>Try again</Button>}
        />
      ) : settled !== '' && found.isPending ? (
        <StateView state="loading" message="Searching the lines" />
      ) : settled !== '' && rows.length === 0 ? (
        <StateView state="nothing_found" message="No line matches." />
      ) : (
        rows.map((item) => lineRow(item, onPick))
      )}
    </>
  )
}

function Home({
  unit,
  unitName,
  path,
  onPick,
  onPickAgent,
  onPickUnit,
  onFilter,
  unitHref,
}: {
  unit: DirectoryUnit
  unitName: string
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
  const directMembers = unit.direct_members ?? []
  const hiddenOwned = unit.owned_hidden_count ?? 0
  const operations = unit.operations
  const median = answerTime(operations?.median_answer_seconds)
  const unlisted = Math.max((unit.responsibility_count ?? 0) - responsibilities.length, 0)
  return (
    <>
      <SidePanelSection title="Details">
        <Lead unit={unit} onPick={onPick} />
        {unit.lead_agent && (
          <ListRow
            size="large"
            mark={<AgentAvatar seed={unit.lead_agent.id} size={32} />}
            title={unit.lead_agent.name}
            sub="Leads this unit"
            onClick={() => onPickAgent(unit.lead_agent!.id)}
          />
        )}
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
          <ResponsibilityLines
            unitName={unitName}
            loaded={responsibilities}
            partial={unlisted > 0}
            onPick={onPick}
          />
        </SidePanelSection>
      )}
      {operations && (
        <SidePanelSection
          title="Agent questions"
          description="Questions agents asked the unit's people, last 7 days"
        >
          <FactList
            facts={[
              { label: 'Questions', value: formatNumber(operations.questions) },
              { label: 'People asked', value: formatNumber(operations.people_asked) },
              ...(median ? [{ label: 'Median answer time', value: median }] : []),
            ]}
            label="Agent questions to this unit"
          />
        </SidePanelSection>
      )}
      <SidePanelSection title="Coverage gaps">
        {coverage.length === 0 ? (
          <ListRow interactive={false} muted title="No gaps found." />
        ) : (
          <QuickFilterRows
            rows={coverage}
            noun={{ one: 'gap', other: 'gaps' }}
            initialCount={FIRST}
            searchText={(gap) => [
              gap.agent?.name ?? '',
              gap.person ? personName(gap.person) : '',
              gapLine(gap),
            ]}
            nothingFound="No gap matches."
          >
            {(visible) =>
              visible.map((gap) => {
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
            }
          </QuickFilterRows>
        )}
      </SidePanelSection>
      {(unit.sub_units.length > 0 || directMembers.length > 0 || agents.length > 0) && (
        <SidePanelSection title="People and agents">
          {unit.sub_units.map((sub) => (
            <ListRow
              key={`unit:${sub}`}
              title={sub}
              sub="Sub-unit"
              onClick={() => onPickUnit(unitParam([...path, sub]))}
            />
          ))}
          <QuickFilterRows
            rows={directMembers}
            noun={{ one: 'person', other: 'people' }}
            initialCount={FIRST}
            searchText={(member) => [personName(member), member.email, member.title ?? '']}
            nothingFound="Nobody matches."
          >
            {(visible) =>
              visible.map((member) => (
                <ListRow
                  key={member.email}
                  size="large"
                  mark={<PersonFace person={member} size={32} />}
                  title={personName(member)}
                  sub={member.title ?? undefined}
                  onClick={() => onPick(member.email)}
                />
              ))
            }
          </QuickFilterRows>
          <QuickFilterRows
            rows={agents}
            noun={{ one: 'agent', other: 'agents' }}
            initialCount={FIRST}
            searchText={(agent) => [agent.name, agent.owner ? personName(agent.owner) : '']}
            nothingFound="No agent matches."
          >
            {(visible) =>
              visible.map((agent) => (
                <ListRow
                  key={agent.id}
                  size="large"
                  mark={<AgentAvatar seed={agent.id} size={32} />}
                  title={agent.name}
                  sub={agent.owner ? `Agent of ${personName(agent.owner)}` : 'Agent'}
                  onClick={() => onPickAgent(agent.id)}
                />
              ))
            }
          </QuickFilterRows>
        </SidePanelSection>
      )}
      {(owned.length > 0 || hiddenOwned > 0) && (
        <SidePanelSection title="Owned">
          <QuickFilterRows
            rows={owned}
            noun={{ one: 'item', other: 'items' }}
            initialCount={FIRST}
            searchText={(item) => [item.name, item.kind.replace('_', ' ')]}
            nothingFound="No item matches."
          >
            {(visible) =>
              visible.map((item) => (
                <ListRow
                  key={`${item.kind}:${item.id}`}
                  title={item.name}
                  sub={item.kind.replace('_', ' ')}
                  href={item.href ?? undefined}
                  interactive={Boolean(item.href)}
                />
              ))
            }
          </QuickFilterRows>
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
      unitName={unit}
      path={query.data.unit_path.length > 0 ? query.data.unit_path : unitPathOf(unit)}
      onPick={onPick}
      onPickAgent={onPickAgent}
      onPickUnit={onPickUnit}
      onFilter={onFilter}
      unitHref={unitHref}
    />
  )
}
