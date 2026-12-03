import { AgentAvatar } from '../../patterns/AgentAvatar'
import { currentBrand } from '../../brand'
import { Badge, Button } from '@keboola/design'
import {
  AppLink,
  GroupHeading,
  InfoTip,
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
import { awayLine } from './away'
import { GroupChips } from './GroupChips'
import { PersonTeam } from './PersonTeam'
import { chartFromHref } from './peopleView'
import { PersonFace } from './PeopleTable'
import { QuickFilterRows } from './QuickFilter'
import { capabilitiesSection, type MyCapabilitiesQuery } from './CapabilitiesSection'
import type { CapabilityDialogMode } from './CapabilityDialog'
import {
  agentHref,
  askHref,
  firstName,
  needsWord,
  personName,
  personStatusLabel,
  type AlsoOwnsItem,
  type DirectoryPerson,
  type PersonAgent,
} from './model'

export interface PersonActions {
  onEditJobDescription: () => void
  onReportCorrection: () => void
  myCapabilities?: MyCapabilitiesQuery
  onCapabilityDialog?: (mode: CapabilityDialogMode) => void
  admin?: boolean
}

export function leadsCount(person: DirectoryPerson): number {
  return person.agents.filter((agent) => agent.status === 'ready').length
}

export function personMeta(person: DirectoryPerson): string {
  const parts: string[] = []
  const status = personStatusLabel(person)
  if (status) parts.push(status)
  const away = awayLine(person.away)
  if (away) parts.push(away)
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
  const ready = person.agents.find((agent) => agent.status === 'ready' && agent.mine)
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
      ...(actions.admin
        ? [
            {
              label: 'Aliases and account',
              href: `/admin/directory?tab=review&person=${encodeURIComponent(person.email)}`,
            },
          ]
        : []),
      ...(person.reports.length > 0
        ? [
            {
              label: 'Show their reporting line',
              href: chartFromHref(person.email),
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

const AGENTS = { one: 'agent', other: 'agents' }

function agentSub(agent: PersonAgent, names: ReadonlyMap<string, string>): string {
  const under = agent.under ? names.get(agent.under) : undefined
  return [agent.role, agent.trust, under ? `under ${under}` : null].filter(Boolean).join(' · ')
}

export function AgentRows({
  person,
  onPick,
}: {
  person: DirectoryPerson
  onPick?: (id: string) => void
}) {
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
                  {...(onPick
                    ? { onClick: () => onPick(agent.id) }
                    : { href: agentHref(agent.id) })}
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

function cadenceWord(cadence: string | null | undefined): string | undefined {
  const text = cadence?.trim()
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : undefined
}

function Responsibilities({ person }: { person: DirectoryPerson }) {
  return (
    <>
      {person.responsibilities.map((item) => {
        const cadence = cadenceWord(item.cadence)
        return (
          <ListRow
            key={item.text}
            interactive={false}
            title={item.text}
            sub={item.note ?? undefined}
            meta={cadence ? <Badge color="gray-inverse">{cadence}</Badge> : undefined}
          />
        )
      })}
    </>
  )
}

function jobHelp(person: DirectoryPerson, first: string): string {
  return person.is_self
    ? 'What you do and what colleagues can come to you for, written by you. These lines are your Responsibilities; agents and chat use them to find who handles a topic.'
    : `What ${first} does and what colleagues can come to them for, written by ${first}. These lines are their Responsibilities; agents and chat use them to find who handles a topic.`
}

export function personSections(person: DirectoryPerson, actions: PersonActions): DetailSection[] {
  const sections: DetailSection[] = []
  const description = person.job_description?.trim()
  const first = firstName(person)
  const edit = person.is_self ? (
    <Button variant="inline" onClick={actions.onEditJobDescription}>
      Edit job description
    </Button>
  ) : undefined
  const lines = person.responsibilities.length > 0
  const wrote = Boolean(description) || lines
  sections.push({
    id: 'job-description',
    title: wrote ? `Job description · written by ${first}` : 'Job description',
    badges: <InfoTip label="About the Job description">{jobHelp(person, first)}</InfoTip>,
    actions: wrote ? edit : undefined,
    frame: false,
    body: wrote ? (
      <>
        {description && <ProseBlock source={description} />}
        {lines && (
          <>
            <GroupHeading
              level="h3"
              label={person.is_self ? 'Colleagues can ask you about' : `Ask ${first} about`}
            />
            <Responsibilities person={person} />
          </>
        )}
      </>
    ) : person.is_self ? (
      <StateView
        state="empty"
        message="You have not written your Job Description yet: what you do and what colleagues can come to you for."
        action={edit}
      />
    ) : (
      <StateView
        state="empty"
        message={`${first} has not written a Job Description yet, so there is nothing to ask them about here.`}
      />
    ),
  })
  if (person.reports.length > 0)
    sections.push({
      id: 'team',
      title: 'Direct reports',
      frame: false,
      body: <PersonTeam person={person} showManager={false} />,
    })
  if (person.agents.length > 0 || (person.private_agent_count ?? 0) > 0)
    sections.push({
      id: 'agents',
      title: `Agents · ${first} answers for them`,
      frame: false,
      body: <AgentRows person={person} />,
    })
  const capabilities = capabilitiesSection({
    person,
    mine: actions.myCapabilities,
    onDialog: actions.onCapabilityDialog,
  })
  if (capabilities) sections.push(capabilities)
  if ((person.groups ?? []).length > 0)
    sections.push({
      id: 'groups',
      title: 'Groups',
      frame: false,
      body: <GroupChips groups={person.groups ?? []} size="md" />,
    })
  if (person.also_owns.length > 0)
    sections.push({
      id: 'also-owns',
      title: `Also owns in ${currentBrand().full}`,
      frame: false,
      body: (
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
  return sections
}
