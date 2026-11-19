import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Button } from '@keboola/design'
import {
  AppLink,
  ListRow,
  ResourceChip,
  StateView,
  StatusMark,
  type DetailHeader,
  type DetailSection,
  type ResourceKind,
} from '../../patterns'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import { ProseBlock } from '../../patterns/ProseView'
import { pluralize } from '../../patterns/pluralize'
import { PersonFace } from './PeopleTable'
import { QuickFilterRows } from './QuickFilter'
import { capabilitiesSection, type MyCapabilitiesQuery } from './CapabilitiesSection'
import type { CapabilityDialogMode } from './CapabilityDialog'
import {
  agentHref,
  askHref,
  firstName,
  needsWord,
  personHref,
  personName,
  personStatusLabel,
  type AlsoOwnsItem,
  type DirectoryPerson,
  type DirectoryPersonCard,
  type PersonAgent,
  alsoOwnsEmpty,
} from './model'

export interface PersonActions {
  onEditJobDescription: () => void
  onReportCorrection: () => void
  myCapabilities?: MyCapabilitiesQuery
  onCapabilityDialog?: (mode: CapabilityDialogMode) => void
}

export function leadsCount(person: DirectoryPerson): number {
  return person.agents.filter((agent) => agent.status === 'ready').length
}

export function personMeta(person: DirectoryPerson): string {
  const parts: string[] = []
  const status = personStatusLabel(person)
  if (status) parts.push(status)
  if (person.manager) parts.push(`Reports to ${personName(person.manager)}`)
  if (person.reports.length > 0) parts.push(pluralize(person.reports.length, 'direct report'))
  const leads = leadsCount(person)
  if (leads > 0) parts.push(pluralize(leads, 'agent'))
  if (person.helped_count !== null && person.helped_count > 0)
    parts.push(`helped ${pluralize(person.helped_count, 'person', 'people')} in 90 days`)
  return parts.join(' · ')
}

export function askTarget(person: DirectoryPerson): { id: string; name: string } | null {
  if (person.ask_agent) return person.ask_agent
  const ready = person.agents.find((agent) => agent.status === 'ready')
  return ready ? { id: ready.id, name: ready.name } : null
}

function PrimaryAction({ person }: { person: DirectoryPerson }) {
  const agent = askTarget(person)
  if (!agent) return null
  return (
    <Button asChild variant="primary">
      <AppLink href={askHref(agent)}>{`Ask ${agent.name}`}</AppLink>
    </Button>
  )
}

export function personHeader(person: DirectoryPerson, actions: PersonActions): DetailHeader {
  const meta = personMeta(person)
  return {
    title: personName(person),
    mark: <PersonFace person={person} size={56} />,
    subtitle:
      person.title || meta ? (
        <>
          {person.title}
          {person.title && meta ? <br /> : null}
          {meta}
        </>
      ) : undefined,
    back: { href: '/people', label: 'People' },
    primaryAction: <PrimaryAction person={person} />,
    secondaryAction: (
      <Button variant="secondary" onClick={actions.onReportCorrection}>
        Report a correction
      </Button>
    ),
    menu: [
      ...(person.is_self
        ? [{ label: 'Edit job description', onSelect: actions.onEditJobDescription }]
        : []),
      ...(person.reports.length > 0
        ? [
            {
              label: 'Show their reporting line',
              href: `/people?from=${encodeURIComponent(person.email)}`,
            },
          ]
        : []),
    ],
  }
}

const OWNS_KIND: Record<AlsoOwnsItem['kind'], { kind: ResourceKind; glyph?: KindGlyphName }> = {
  metric: { kind: 'metric' },
  decision_domain: { kind: 'memory', glyph: 'definitions' },
  curated_domain: { kind: 'memory' },
}

interface TeamMember {
  card: DirectoryPersonCard
  role?: string
}

const PEOPLE = { one: 'person', other: 'people' }
const AGENTS = { one: 'agent', other: 'agents' }

function teamRow({ card, role }: TeamMember) {
  const sub = [role, card.title].filter(Boolean).join(' · ')
  return (
    <ListRow
      key={card.email}
      href={personHref(card.email)}
      mark={<PersonFace person={card} size={32} />}
      size="large"
      title={personName(card)}
      sub={sub || undefined}
    />
  )
}

function Team({ person }: { person: DirectoryPerson }) {
  const members: TeamMember[] = [
    ...(person.manager ? [{ card: person.manager, role: 'Reports to' }] : []),
    ...person.reports.map((card) => ({ card })),
  ]
  return (
    <QuickFilterRows
      rows={members}
      noun={PEOPLE}
      searchText={({ card, role }) => [personName(card), card.email, card.title ?? '', role ?? '']}
      nothingFound="Nobody in this team matches your search."
    >
      {(visible) => visible.map(teamRow)}
    </QuickFilterRows>
  )
}

function agentSub(agent: PersonAgent, names: ReadonlyMap<string, string>): string {
  const under = agent.under ? names.get(agent.under) : undefined
  return [agent.role, agent.trust, under ? `under ${under}` : null].filter(Boolean).join(' · ')
}

export function AgentRows({ person }: { person: DirectoryPerson }) {
  const names = new Map(person.agents.map((agent) => [agent.id, agent.name]))
  const owner = { email: person.email, user_id: person.user_id, name: person.name }
  return (
    <>
      {person.agents.length > 0 && (
        <QuickFilterRows
          rows={person.agents}
          noun={AGENTS}
          searchText={(agent) => [agent.name, agentSub(agent, names)]}
          nothingFound="No agent matches your search."
        >
          {(visible) =>
            visible.map((agent) => {
              const word = needsWord(agent.needs, owner)
              return (
                <ListRow
                  key={agent.id}
                  size="large"
                  href={agentHref(agent.id)}
                  mark={
                    <AgentAvatar seed={agent.id} size={32} outline={agent.status === 'draft'} />
                  }
                  title={agent.name}
                  sub={agentSub(agent, names) || undefined}
                  trailing={
                    word ? (
                      <StatusMark quiet tone="needs-you" label={word} />
                    ) : agent.status === 'draft' ? (
                      <StatusMark quiet tone="draft" />
                    ) : undefined
                  }
                />
              )
            })
          }
        </QuickFilterRows>
      )}
      {(person.private_agent_count ?? 0) > 0 && (
        <ListRow
          interactive={false}
          muted
          title={pluralize(person.private_agent_count ?? 0, 'private agent')}
        />
      )}
    </>
  )
}

function Responsibilities({ person }: { person: DirectoryPerson }) {
  return (
    <>
      {person.responsibilities.map((item) => (
        <ListRow
          key={item.text}
          interactive={false}
          title={item.text}
          sub={[item.note, item.cadence].filter(Boolean).join(' · ') || undefined}
        />
      ))}
    </>
  )
}

export function personSections(person: DirectoryPerson, actions: PersonActions): DetailSection[] {
  const sections: DetailSection[] = []
  const description = person.job_description?.trim()
  if (description)
    sections.push({
      id: 'job-description',
      title: '',
      frame: false,
      body: <ProseBlock source={description} />,
    })
  const first = firstName(person)
  if (person.responsibilities.length > 0)
    sections.push({
      id: 'answers-for',
      title: `Responsibilities · written by ${first}`,
      actions: person.is_self ? (
        <Button variant="inline" onClick={actions.onEditJobDescription}>
          Edit job description
        </Button>
      ) : undefined,
      frame: false,
      body: <Responsibilities person={person} />,
    })
  else if (person.is_self)
    sections.push({
      id: 'answers-for',
      title: 'Responsibilities',
      frame: false,
      body: (
        <StateView
          state="empty"
          message="No responsibilities yet"
          action={
            <Button variant="inline" onClick={actions.onEditJobDescription}>
              Edit job description
            </Button>
          }
        />
      ),
    })
  else
    sections.push({
      id: 'answers-for',
      title: 'Responsibilities',
      frame: false,
      body: <StateView state="empty" message="No Job Description yet." />,
    })
  const capabilities = capabilitiesSection({
    person,
    mine: actions.myCapabilities,
    onDialog: actions.onCapabilityDialog,
  })
  if (capabilities) sections.push(capabilities)
  sections.push({
    id: 'also-owns',
    title: 'Also owns in Agnes',
    frame: false,
    body:
      person.also_owns.length === 0 ? (
        <StateView state="empty" message={alsoOwnsEmpty(person, first)} />
      ) : (
        <>
          {person.also_owns.map((item) => (
            <ResourceChip
              key={`${item.kind}:${item.id}`}
              kind={OWNS_KIND[item.kind].kind}
              glyph={OWNS_KIND[item.kind].glyph}
              name={item.name}
              href={item.href ?? undefined}
              size="sm"
            />
          ))}
        </>
      ),
  })
  if (person.manager || person.reports.length > 0)
    sections.push({
      id: 'team',
      title: 'Team',
      frame: false,
      body: <Team person={person} />,
    })
  if (person.agents.length > 0 || (person.private_agent_count ?? 0) > 0)
    sections.push({
      id: 'agents',
      title: `Agents · ${first} answers for them`,
      frame: false,
      body: <AgentRows person={person} />,
    })
  return sections
}
