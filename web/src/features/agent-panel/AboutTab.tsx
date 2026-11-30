import { FactList, ReadMore, ResourceChip, type Fact } from '../../patterns'
import type { ResourceKind } from '../../patterns/ResourceChip'
import type { AgentPanel, AgentPanelApi } from './api'
import { computersAvailable } from '../computers/api'
import { ComputerSection } from './ComputerSection'
import { AdminToolsSection } from './AdminToolsSection'
import { openEndedLine, otherChannelsLine } from './model'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { PlaceAbout, peopleAvailable } from './PlaceAbout'

type Area = NonNullable<AgentPanel['reach']>['areas'][number]

const AREA_LABEL: Record<string, string> = {
  data: 'Data',
  skills: 'Skills',
  connections: 'Connections',
  memory: 'Memory',
}

const AREA_KIND: Record<string, ResourceKind> = {
  data: 'data',
  skills: 'skill',
  connections: 'connection',
  memory: 'memory',
}

const AREA_ORDER = ['data', 'skills', 'connections', 'memory']

function areaValue(panel: AgentPanel, area: Area) {
  if (area.unresolved) return <span>Couldn’t be checked right now.</span>
  const items = area.items ?? []
  const hidden =
    area.hidden_label || (area.hidden_count > 0 ? `${area.hidden_count} you can’t see` : null)
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      {area.open_ended ? <strong>{openEndedLine(panel)}</strong> : null}
      {items.length > 0 ? (
        <span className="tw:flex tw:flex-wrap tw:gap-1">
          {items.map((item) => (
            <ResourceChip
              key={`${item.type}:${item.name}`}
              kind={AREA_KIND[area.area] ?? 'data'}
              name={item.name}
              size="sm"
              neutral
            />
          ))}
        </span>
      ) : null}
      {hidden ? <span>{hidden}</span> : null}
    </span>
  )
}

function actsAsOwnerFacts(panel: AgentPanel): Fact[] {
  const reach = panel.reach
  const owner = panel.owner_name ?? 'its owner'
  if (!reach || panel.relation === 'owner') return []
  const facts: Fact[] = []
  const named = (reach.acts_as_owner ?? []).map((c) => c.name)
  if (named.length > 0)
    facts.push({
      label: 'Acts as its owner',
      tone: 'warn',
      value: `${named.join(', ')} ${pluralWord(named.length, 'acts', 'act')} as ${owner}. Anything you change through ${pluralWord(named.length, 'it', 'them')} is changed under their account.`,
    })
  const hidden = reach.acts_as_owner_hidden ?? 0
  if (hidden > 0)
    facts.push({
      label: 'Acts as its owner',
      tone: 'warn',
      key: 'acts-as-hidden',
      value: `${pluralize(hidden, 'connection you can’t see acts', 'connections you can’t see act')} as ${owner}. Anything changed through ${pluralWord(hidden, 'it is', 'them is')} changed under their account.`,
    })
  return facts
}

export function reachFacts(panel: AgentPanel): Fact[] {
  if (panel.reach?.unavailable)
    return [
      {
        label: 'Reach',
        tone: 'warn',
        value: 'Couldn’t check what this agent can reach right now. Reopen the panel to try again.',
      },
    ]
  const areas = [...(panel.reach?.areas ?? [])].sort(
    (a, b) => AREA_ORDER.indexOf(a.area) - AREA_ORDER.indexOf(b.area),
  )
  return areas
    .filter((a) => a.open_ended || a.unresolved || (a.items?.length ?? 0) > 0 || a.hidden_count > 0)
    .map((a): Fact => ({
      label: AREA_LABEL[a.area] ?? a.area,
      value: areaValue(panel, a),
      key: a.area,
    }))
    .concat(actsAsOwnerFacts(panel))
}

export function aboutFacts(panel: AgentPanel): Fact[] {
  const facts: Fact[] = []
  if (panel.role) facts.push({ label: 'What it does', value: panel.role })
  if (panel.description)
    facts.push({ label: 'Description', value: <ReadMore lines={4}>{panel.description}</ReadMore> })
  facts.push({
    label: 'Owner',
    value: panel.relation === 'owner' ? 'You' : (panel.owner_name ?? 'Unknown'),
  })
  facts.push(...reachFacts(panel))
  if (panel.relation === 'owner' && panel.kind !== 'default') {
    const other = otherChannelsLine(panel.other_channel_count)
    if (panel.channels.length > 0 || other)
      facts.push({
        label: 'Team channels',
        value: (
          <span className="tw:flex tw:flex-col tw:gap-1">
            {panel.channels.length > 0 ? (
              <span className="tw:flex tw:flex-wrap tw:gap-1">
                {panel.channels.map((c) => (
                  <ResourceChip
                    key={c.id}
                    kind="group"
                    name={c.name}
                    href={`/chat?channel=${encodeURIComponent(c.id)}`}
                    size="sm"
                  />
                ))}
              </span>
            ) : null}
            {other ? <span>{other}</span> : null}
          </span>
        ),
      })
  }
  return facts
}

export function AboutTab({ panel, api }: { panel: AgentPanel; api?: AgentPanelApi }) {
  const computer = api !== undefined && panel.relation === 'owner' && computersAvailable()
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <FactList facts={aboutFacts(panel)} layout="columns" />
      {peopleAvailable() && panel.kind !== 'default' ? (
        <PlaceAbout agentId={panel.agent_id} canEdit={panel.relation === 'owner'} />
      ) : null}
      {computer ? <ComputerSection api={api} panel={panel} /> : null}
      {api !== undefined && panel.admin_tools ? (
        <AdminToolsSection api={api} panel={panel} />
      ) : null}
    </div>
  )
}
