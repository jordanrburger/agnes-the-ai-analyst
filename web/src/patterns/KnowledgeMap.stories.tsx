import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import {
  KnowledgeMap,
  KnowledgeMapExcerpt,
  KnowledgeMapExplorer,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
  type KnowledgeMapProps,
  type KnowledgeMapView,
} from './KnowledgeMap'

const clients = [
  'Northwind Traders',
  'Contoso Bank',
  'Fabrikam',
  'Helix Health',
  'Bluefin Logistics',
]
const industries = ['Retail', 'Fintech', 'Manufacturing', 'Healthcare', 'Logistics']
const offerings = ['Churn modelling', 'Pricing analytics', 'Customer 360']
const people = ['Dana Novák', 'Petr Svoboda', 'Lucie Horáková', 'Martin Král']

const nodes: KnowledgeMapNode[] = [
  ...clients.map((label, i) => ({ id: `c${i}`, label, group: 'client', weight: 4 })),
  ...industries.map((label, i) => ({ id: `i${i}`, label, group: 'industry', weight: 2 })),
  ...offerings.map((label, i) => ({ id: `o${i}`, label, group: 'service_offering', weight: 5 })),
  ...people.map((label, i) => ({ id: `p${i}`, label, group: 'person', weight: 3 })),
]

const links: KnowledgeMapLink[] = [
  ...clients.map((_, i) => ({ source: `c${i}`, target: `i${i}`, label: 'in industry' })),
  ...clients.map((_, i) => ({ source: `c${i}`, target: `o${i % 3}`, label: 'buys' })),
  ...clients.map((_, i) => ({ source: `p${i % 4}`, target: `c${i}`, label: 'leads' })),
  { source: 'c1', target: 'o2', label: 'buys' },
]

const groups = [
  { key: 'client', label: 'Clients', count: clients.length },
  { key: 'person', label: 'People', count: people.length },
  { key: 'industry', label: 'Industries', count: industries.length },
  { key: 'service_offering', label: 'Service offerings', count: offerings.length },
]

const meta = {
  title: 'Patterns/KnowledgeMap',
  component: KnowledgeMap,
  args: {
    label: 'Map of what Agnes knows',
    title: 'What Agnes knows',
    meta: '17 entities and 16 relationships found in the documents you can read.',
    nodes,
    links,
    groups,
  },
} satisfies Meta<typeof KnowledgeMap>

export default meta
type Story = StoryObj<typeof meta>

function Pickable(props: KnowledgeMapProps) {
  const [selected, setSelected] = useState<string | null>(null)
  const [view, setView] = useState<KnowledgeMapView>('2d')
  return (
    <KnowledgeMap
      {...props}
      selectedId={selected}
      onSelect={setSelected}
      view={view}
      onViewChange={setView}
    />
  )
}

export const Card: Story = { render: (args) => <Pickable {...args} /> }

const MANY_GROUPS = [
  { key: 'person', label: 'People', share: 277 },
  { key: 'finding', label: 'Findings', share: 99 },
  { key: 'engagement', label: 'Engagements', share: 94 },
  { key: 'client', label: 'Clients', share: 86 },
  { key: 'tool', label: 'Tools', share: 62 },
  { key: 'service_offering', label: 'Service offerings', share: 12 },
  { key: 'industry', label: 'Industries', share: 10 },
]

const manyNodes: KnowledgeMapNode[] = MANY_GROUPS.flatMap(({ key, label, share }) =>
  Array.from({ length: share }, (_, i) => ({
    id: `${key}-${i}`,
    label: `${label} ${i + 1}`,
    group: key,
    weight: 1 + (((i + 1) * 7919) % 97 === 0 ? 40 : (i * 31) % 6),
  })),
)

const manyLinks: KnowledgeMapLink[] = manyNodes.flatMap((node, at) =>
  at % 5 === 4
    ? []
    : [{ source: node.id, target: manyNodes[((at * 2654435761) >>> 0) % manyNodes.length]!.id }],
)

export const ManyEntities: Story = {
  args: {
    meta: `${manyNodes.length} entities and ${manyLinks.length} relationships found in the documents you can read.`,
    nodes: manyNodes,
    links: manyLinks,
    groups: MANY_GROUPS.map(({ key, label, share }) => ({ key, label, count: share })),
    height: 420,
  },
  render: (args) => <Pickable {...args} />,
}

export const Selected: Story = { args: { selectedId: 'c1' } }

export const BareInPanel: Story = {
  args: { bare: true, height: 200, selectedId: 'c0' },
  render: (args) => (
    <div style={{ maxWidth: 380 }}>
      <KnowledgeMap {...args} />
    </div>
  ),
}

const ringGroups = [
  { key: 'center', label: 'This artifact', count: 1 },
  { key: 'artifact', label: 'Artifacts', count: 6 },
  { key: 'decision', label: 'Decisions', count: 22 },
]

const ringNodes: KnowledgeMapNode[] = [
  { id: 'r', label: 'Q4 pricing strategy review', group: 'center', weight: 4 },
  ...Array.from({ length: 6 }, (_, i) => ({
    id: `ra${i}`,
    label: `Related artifact ${i + 1}`,
    group: 'artifact',
    weight: 1,
  })),
  ...Array.from({ length: 22 }, (_, i) => ({
    id: `rd${i}`,
    label: `Decision number ${i + 1} about pricing`,
    group: 'decision',
    weight: 2,
  })),
]

export const RingsInPanel: Story = {
  args: {
    bare: true,
    legend: true,
    rings: true,
    height: 540,
    nodes: ringNodes,
    links: ringNodes.slice(1).map((node) => ({ source: 'r', target: node.id })),
    groups: ringGroups,
  },
}

export const Loading: Story = { args: { loading: true } }

export const Failed: Story = {
  args: {
    nodes: [],
    links: [],
    groups: [],
    failed: 'The map could not be loaded. Reload the page to try again.',
  },
}

export const Blocked: Story = {
  args: {
    nodes: [],
    links: [],
    groups: [],
    blocked: "The map isn't available in this mode. Leave it to see yours.",
  },
}

export const Collapsed: Story = { args: { collapsed: true, onCollapsedChange: () => undefined } }

function ExplorerDemo(props: KnowledgeMapProps) {
  const [selected, setSelected] = useState<string | null>('c1')
  const [open, setOpen] = useState(true)
  const [view, setView] = useState<KnowledgeMapView>('2d')
  const picked = nodes.find((n) => n.id === selected)
  return (
    <>
      <KnowledgeMap {...props} onExplore={() => setOpen(true)} />
      <KnowledgeMapExplorer
        open={open}
        onClose={() => setOpen(false)}
        title="What Agnes knows"
        meta={props.meta}
        label={props.label}
        nodes={props.nodes}
        links={props.links}
        groups={props.groups}
        selectedId={selected}
        onSelect={setSelected}
        view={view}
        onViewChange={setView}
        panels={
          picked
            ? [
                {
                  key: 'entity',
                  title: picked.label,
                  subtitle: 'Client',
                  onClose: () => setSelected(null),
                  content: (
                    <KnowledgeMapExcerpt
                      text="Contoso Bank is a fintech company headquartered in DACH. We are delivering customer 360 for Contoso Bank."
                      quote="We are delivering customer 360 for Contoso Bank."
                    />
                  ),
                },
              ]
            : []
        }
      />
    </>
  )
}

export const Explorer: Story = { render: (args) => <ExplorerDemo {...args} /> }
