import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgentAvatar } from './AgentAvatar'
import { IDENTITY_COLORS } from './identityColors'
import { LogoOrMonogram } from './LogoOrMonogram'
import {
  OrgChart,
  OrgChartChip,
  OrgChartControls,
  OrgChartDots,
  OrgChartReserve,
  OrgChartTeam,
  type OrgChartNode,
  type OrgChartTeamPerson,
  type OrgChartTree,
} from './OrgChart'

function card(
  id: string,
  title: string,
  childCount: number,
  extra: Partial<OrgChartNode> = {},
): OrgChartNode {
  return {
    id,
    title,
    subtitle: 'Finance',
    childCount,
    missing: 0,
    toggleLabel: `Show who is under ${title}`,
    groupLabel: `Under ${title}`,
    loadingLabel: `Loading ${title}`,
    moreLabel: 'Show more',
    href: '#',
    details:
      extra.kind === 'accent'
        ? undefined
        : [
            'Prague office',
            `${id}@example.test`,
            childCount > 0 ? `${childCount} reports` : 'Away until Fri 28 Nov',
          ],
    avatar:
      extra.kind === 'accent' ? (
        <AgentAvatar seed={id} size={extra.slim ? 20 : 28} />
      ) : (
        <LogoOrMonogram name={title} size={28} neutral />
      ),
    ...extra,
  }
}

const NODES = [
  card('ava', 'Ava Novak', 3, { subtitle: 'Head of Finance', reports: 2, agents: 1 }),
  card('ben', 'Ben Král', 2, { current: true, title: 'Ben Král (you)', reports: 2 }),
  card('cleo', 'Cleo Dvořák', 4, { reports: 4 }),
  card('dan', 'Dan Marek', 0),
  card('eva', 'Eva Horák', 0),
  card('desk', 'Release Desk', 2, {
    kind: 'accent',
    subtitle: 'Agent-led · Accountable: Ava Novak',
    group: {
      title: 'Release Desk',
      caption: 'agent-led unit',
      detail: 'led by Release Desk · accountable Ava Novak',
    },
  }),
  card('fix', 'Fixer', 0, { kind: 'accent', slim: true, subtitle: 'Accountable: Ava Novak' }),
  card('check', 'Checker', 0, { kind: 'accent', slim: true, subtitle: 'Accountable: Ava Novak' }),
]

const TREE: OrgChartTree = {
  nodes: new Map(NODES.map((node) => [node.id, node])),
  children: new Map([
    ['ava', ['ben', 'cleo', 'desk']],
    ['ben', ['dan', 'eva']],
    ['desk', ['fix', 'check']],
  ]),
  roots: ['ava'],
}

const TEAM = Array.from({ length: 9 }, (_, index) =>
  card(`m${index}`, `Member ${index + 1}`, 0, {
    unit: index % 2 === 0 ? 'Finance' : 'Sales',
    avatar: <LogoOrMonogram name={`Member ${index + 1}`} size={32} />,
  }),
)

const WIDE: OrgChartTree = {
  nodes: new Map([card('lead', 'Team Lead', TEAM.length), ...TEAM].map((node) => [node.id, node])),
  children: new Map([['lead', TEAM.map((node) => node.id)]]),
  roots: ['lead'],
}

const closed = new Set(['cleo'])

const base = {
  label: 'Reporting lines',
  tree: TREE,
  isOpen: (id: string) => !closed.has(id),
  onToggle: () => undefined,
  onLoadMore: () => undefined,
  loading: new Set<string>(),
  failed: new Map<string, string>(),
  retryLabel: 'This could not be loaded. Press Enter to try again.',
  path: new Set(['ava', 'ben']),
  active: 'ben',
  resetKey: 'story',
}

const meta = {
  title: 'Patterns/OrgChart',
  component: OrgChart,
  args: base,
} satisfies Meta<typeof OrgChart>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const PathView: Story = {
  args: { stubs: new Map([['ava', ['ben']]]), onStub: () => undefined },
}

export const LeafTeamAroundASpine: Story = {
  args: { tree: WIDE, isOpen: () => true, path: new Set(), active: 'lead' },
}

export const WithMyPlace: Story = {
  args: { mine: { id: 'ben', label: 'My place' } },
}

export const Highlighted: Story = {
  args: {
    summary: '1 lead in the company',
    selected: 'ben',
    exportAgentsLabel: 'Agents',
  },
}

export const WithHeat: Story = {
  args: {
    tree: {
      ...TREE,
      nodes: new Map(
        [...TREE.nodes].map(([id, node], index) => [
          id,
          { ...node, heat: ((index % 3) + 1) as 1 | 2 | 3 },
        ]),
      ),
    },
  },
}

export const StartedFromAPerson: Story = { args: { start: 'ava' } }

export const WithControls: Story = {
  args: {
    controls: (
      <OrgChartControls
        chip={
          <OrgChartChip
            label="From: Ava Novak"
            clearLabel="Back to the top"
            onClear={() => undefined}
          />
        }
        onExpandAll={() => undefined}
        onCollapseAll={() => undefined}
      />
    ),
  },
}

const DOTS = [0, 2].map((slot, index) => ({
  id: `g${index + 1}`,
  label: index === 0 ? 'Platform guild' : 'CS leads',
  main: IDENTITY_COLORS[slot]?.main ?? '',
  mainDark: IDENTITY_COLORS[slot]?.mainDark ?? '',
  slot,
}))

const DOTS_LABEL = 'Groups: Platform guild, CS leads'

export const WithGroupDots: Story = {
  args: {
    lensOn: true,
    exportKey: {
      title: 'Groups',
      rows: DOTS.map((dot, index) => ({
        label: dot.label,
        main: dot.main,
        mainDark: dot.mainDark,
        detail: index === 0 ? '12 members' : '4 members',
      })),
    },
    tree: {
      ...TREE,
      nodes: new Map(
        [...TREE.nodes].map(([id, node], index) => [
          id,
          index % 2 === 0
            ? { ...node, unit: undefined, dots: DOTS, dotsLabel: DOTS_LABEL }
            : { ...node, unit: undefined, muted: true },
        ]),
      ),
    },
  },
}

export const DotsAlone: Story = {
  render: () => <OrgChartDots dots={DOTS} label={DOTS_LABEL} />,
}

export const ReservedHeight: Story = {
  render: () => (
    <OrgChartReserve>
      <p>The frame keeps the chart's height while its data loads.</p>
    </OrgChartReserve>
  ),
}

function teamPerson(
  id: string,
  name: string,
  subtitle: string,
  counts?: string,
): OrgChartTeamPerson {
  return {
    id,
    name,
    subtitle,
    counts,
    avatar: <LogoOrMonogram name={name} seed={id} size={36} neutral />,
  }
}

export const Team: Story = {
  render: () => (
    <OrgChartTeam
      label="Org chart"
      trail={[
        { id: 'ceo', label: 'Alex Morgan' },
        { id: 'cto', label: 'Priya Nair' },
      ]}
      manager={teamPerson('ceo', 'Alex Morgan', 'Chief Executive Officer', '6 reports')}
      focus={{
        ...teamPerson('cto', 'Priya Nair', 'Chief Technology Officer', '5 reports · 2 agents'),
        agents: [
          { id: 'a1', name: 'Incident summarizer', avatarSeed: 'a1', href: '#' },
          { id: 'a2', name: 'Cloud cost watcher', avatarSeed: 'a2', href: '#' },
        ],
      }}
      reports={[
        teamPerson('l1', 'Isabel Duarte', 'Engineering Lead, Infrastructure', '3 reports'),
        teamPerson('l2', 'Jonas Weber', 'Engineering Lead, Platform', '5 reports · 1 agent'),
        { ...teamPerson('l3', 'Maya Cohen', 'Engineering Lead, Data', '4 reports'), you: true },
      ]}
      reportsLabel="Priya Nair · 3 direct reports"
      emptyLabel="Nobody reports to Priya Nair."
      strays={{
        title: 'Agents with no owner',
        note: 'Their accountable person is not in the directory.',
        agents: [{ id: 's1', name: 'Ad spend watcher', avatarSeed: 's1', href: '#' }],
      }}
      onFocus={() => undefined}
      onOpen={() => undefined}
    />
  ),
}
