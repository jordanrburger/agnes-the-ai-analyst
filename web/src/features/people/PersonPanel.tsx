import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  FactList,
  ListRow,
  SidePanelSection,
  StateView,
  type Fact,
  type IndexAside,
  type SidePanelBar,
} from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { pluralize } from '../../patterns/pluralize'
import { agentKey, peopleApi, personKey, unitKey } from './api'
import { AgentPanel, agentUse } from './AgentPanel'
import { awayLine } from './away'
import { CorrectionDialog } from './CorrectionDialog'
import { GroupChips } from './GroupChips'
import {
  agentHref,
  askHref,
  firstName,
  personHref,
  personName,
  personStatusLabel,
  unitParam,
  unitPathOf,
  type DirectoryPerson,
} from './model'
import { AgentRows, askTarget } from './PersonSections'
import { UnitLinks } from './PersonFacts'
import { PersonTeam } from './PersonTeam'
import { QuickFilterRows } from './QuickFilter'
import { UnitPanel, unitSubtitle } from './UnitPanel'

const FIRST = 3

export function teamLine(person: DirectoryPerson): string | undefined {
  const agents = person.agents.length + (person.private_agent_count ?? 0)
  return (
    [
      person.reports.length > 0 ? pluralize(person.reports.length, 'report') : null,
      agents > 0 ? pluralize(agents, 'agent') : null,
    ]
      .filter(Boolean)
      .join(' · ') || undefined
  )
}

function details(person: DirectoryPerson, unitHref?: (path: readonly string[]) => string): Fact[] {
  const path = person.unit_path ?? (person.unit ? [person.unit] : [])
  const status = [personStatusLabel(person), awayLine(person.away)].filter(Boolean).join(' · ')
  return [
    ...(status ? [{ label: 'Status', value: status }] : []),
    ...(person.in_directory ? [] : [{ label: 'Directory', value: 'Not in the directory' }]),
    ...(path.length > 0
      ? [{ label: 'Unit', value: <UnitLinks path={path} hrefOf={unitHref} /> }]
      : []),
    ...(person.title ? [{ label: 'Title', value: person.title }] : []),
    {
      label: 'Email',
      value: <AppLink href={`mailto:${person.email}`}>{person.email}</AppLink>,
    },
    ...(person.backup
      ? [{ label: 'Backup for their agents', value: personName(person.backup) }]
      : []),
  ]
}

function Facts({
  person,
  onPick,
  onPickAgent,
  unitHref,
}: {
  person: DirectoryPerson
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  unitHref?: (path: readonly string[]) => string
}) {
  const capabilities = person.capabilities ?? []
  const boss = person.manager?.email
  const above = useQuery({
    queryKey: personKey(boss ?? ''),
    queryFn: () => peopleApi.person(boss ?? ''),
    enabled: Boolean(boss),
  })
  const colleagues = (above.data?.reports ?? []).filter((card) => card.email !== person.email)
  const first = firstName(person)
  return (
    <>
      <SidePanelSection title="Details">
        <FactList facts={details(person, unitHref)} label="About this person" />
      </SidePanelSection>
      <SidePanelSection
        title="Responsibilities"
        description={
          person.responsibilities.length > 0
            ? person.is_self
              ? 'What colleagues can come to you for'
              : `What colleagues can come to ${first} for`
            : undefined
        }
      >
        {person.responsibilities.length === 0 ? (
          <ListRow
            interactive={false}
            muted
            title={
              person.is_self
                ? 'You have not written down what colleagues can come to you for yet. Add it to your Job Description on your profile.'
                : `${first} has not written down what colleagues can come to them for yet.`
            }
          />
        ) : (
          <QuickFilterRows
            rows={person.responsibilities}
            noun={{ one: 'Responsibility', other: 'Responsibilities' }}
            initialCount={FIRST}
            searchText={(item) => [item.text, item.note ?? '']}
            nothingFound="No Responsibility matches."
          >
            {(visible) =>
              visible.map((item) => (
                <ListRow
                  key={item.text}
                  interactive={false}
                  title={item.text}
                  sub={item.note ?? undefined}
                />
              ))
            }
          </QuickFilterRows>
        )}
      </SidePanelSection>
      {capabilities.length > 0 && (
        <SidePanelSection
          title="Capabilities"
          description={`What colleagues have confirmed ${person.is_self ? 'you' : first} helped with`}
        >
          <QuickFilterRows
            rows={capabilities}
            noun={{ one: 'Capability', other: 'Capabilities' }}
            initialCount={FIRST}
            searchText={(item) => item.name}
            nothingFound="No Capability matches."
          >
            {(visible) =>
              visible.map((item) => (
                <ListRow
                  key={item.id}
                  interactive={false}
                  title={item.name}
                  sub={item.confirmations > 0 ? `confirmed ${item.confirmations}×` : undefined}
                />
              ))
            }
          </QuickFilterRows>
        </SidePanelSection>
      )}
      {(person.groups ?? []).length > 0 && (
        <SidePanelSection title="Groups">
          <GroupChips groups={person.groups ?? []} />
        </SidePanelSection>
      )}
      <SidePanelSection title="Team" description={teamLine(person)}>
        <PersonTeam
          person={person}
          colleagues={colleagues}
          onPick={onPick}
          colleaguesFailed={above.isError}
          onRetryColleagues={() => void above.refetch()}
        />
      </SidePanelSection>
      {person.agents.length > 0 && (
        <SidePanelSection title="Agents">
          <AgentRows person={person} onPick={onPickAgent} />
        </SidePanelSection>
      )}
    </>
  )
}

export function PersonPanel({
  email,
  onPick,
  onPickAgent,
  unitHref,
}: {
  email: string
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  unitHref?: (path: readonly string[]) => string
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
  return <Facts person={query.data} onPick={onPick} onPickAgent={onPickAgent} unitHref={unitHref} />
}

export function usePeopleAside({
  email,
  agent,
  unit,
  isAdmin,
  onClose,
  onPick,
  onPickAgent,
  onPickUnit,
  onFilterUnit,
  onStartChart,
  unitHref,
}: {
  email: string | undefined
  agent?: string
  unit?: string
  onPickUnit?: (path: string) => void
  onFilterUnit?: (path: string) => void
  isAdmin: boolean
  unitHref?: (path: readonly string[]) => string
  onClose: () => void
  onPick: (email: string) => void
  onPickAgent: (id: string) => void
  onStartChart: (email: string) => void
}): IndexAside {
  const person = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: Boolean(email),
  })
  const shownAgent = email ? undefined : agent
  const shownUnit = email || agent ? undefined : unit
  const home = useQuery({
    queryKey: unitKey(shownUnit ?? ''),
    queryFn: () => peopleApi.unit(shownUnit ?? ''),
    enabled: Boolean(shownUnit),
  })
  const brief = useQuery({
    queryKey: agentKey(shownAgent ?? ''),
    queryFn: () => peopleApi.agent(shownAgent ?? ''),
    enabled: Boolean(shownAgent),
  })
  const [reporting, setReporting] = useState(false)
  const who = email ? person.data : undefined
  const what = shownAgent ? brief.data : undefined
  const place = shownUnit ? home.data : undefined
  const title = who
    ? personName(who)
    : what
      ? what.name
      : place
        ? place.unit
        : (email ??
          (shownAgent
            ? 'Agent'
            : shownUnit
              ? (shownUnit.split('/').pop()?.trim() ?? 'Unit')
              : 'Person'))
  const subtitle = who
    ? [who.title, who.unit].filter(Boolean).join(' · ') || undefined
    : what
      ? [what.role || 'Agent', what.status === 'draft' ? 'Draft' : null].filter(Boolean).join(' · ')
      : place
        ? unitSubtitle(place)
        : undefined
  const ask = who ? askTarget(who) : null
  const usable = what ? agentUse(what) !== 'none' : false
  const askButton = (target: { id: string; name: string }) => (
    <Button asChild variant="primary" size="small">
      <AppLink href={askHref(target)}>{`Ask ${target.name}`}</AppLink>
    </Button>
  )
  const bar: SidePanelBar | undefined = who
    ? {
        buttons: ask ? askButton(ask) : undefined,
        menu: [
          ...(who.in_directory
            ? [{ label: 'Start chart here', onSelect: () => onStartChart(who.email) }]
            : []),
          { label: 'Report a correction…', onSelect: () => setReporting(true) },
        ],
        fullPage: { href: personHref(who.email), label: 'Open profile' },
      }
    : what
      ? usable
        ? { buttons: askButton(what), fullPage: { href: agentHref(what.id), label: 'Open agent' } }
        : isAdmin
          ? {
              menu: [
                {
                  label: 'Manage in Admin',
                  href: `/admin/agents#agent-${encodeURIComponent(what.id)}`,
                },
              ],
            }
          : undefined
      : place && onFilterUnit
        ? {
            buttons: (
              <Button
                variant="secondary"
                size="small"
                onClick={() =>
                  onFilterUnit(
                    unitParam(
                      place.unit_path.length > 0 ? place.unit_path : unitPathOf(shownUnit ?? ''),
                    ),
                  )
                }
              >
                Filter by this unit
              </Button>
            ),
          }
        : undefined
  return {
    open: Boolean(email || shownAgent || shownUnit),
    label: shownAgent ? 'Agent' : shownUnit ? 'Unit' : 'Person',
    onClose,
    title,
    subtitle,
    bar,
    content: email ? (
      <>
        <PersonPanel email={email} onPick={onPick} onPickAgent={onPickAgent} unitHref={unitHref} />
        {who && (
          <CorrectionDialog person={who} open={reporting} onClose={() => setReporting(false)} />
        )}
      </>
    ) : shownAgent ? (
      <AgentPanel id={shownAgent} onPick={onPick} onPickAgent={onPickAgent} unitHref={unitHref} />
    ) : shownUnit ? (
      <UnitPanel
        unit={shownUnit}
        unitHref={unitHref}
        onPick={onPick}
        onPickAgent={onPickAgent}
        onPickUnit={onPickUnit ?? (() => undefined)}
      />
    ) : null,
    focusKey: email ?? shownAgent ?? shownUnit ?? null,
  }
}
