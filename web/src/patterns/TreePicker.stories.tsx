import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { TreePicker, type TreeNode, type TreeSearchResult } from './TreePicker'

interface FakeNode extends TreeNode {
  children?: FakeNode[]
}

const folder = (id: string, name: string, children: FakeNode[] = []): FakeNode => ({
  id,
  name,
  branch: true,
  meta: `${children.length} item${children.length === 1 ? '' : 's'}`,
  children,
})

const TREE: FakeNode[] = [
  {
    id: 'site-finance',
    name: 'Finance',
    branch: true,
    selectable: false,
    children: [
      {
        id: 'drive-finance-docs',
        name: 'Documents',
        branch: true,
        selectable: false,
        children: [
          folder('f-budget', 'Budget 2026', [
            folder('f-budget-q1', 'Q1'),
            folder('f-budget-q2', 'Q2'),
          ]),
          folder('f-invoices', 'Invoices'),
          folder('f-contracts', 'Contracts'),
        ],
      },
    ],
  },
  {
    id: 'site-people',
    name: 'People',
    branch: true,
    selectable: false,
    children: [
      {
        id: 'drive-people-docs',
        name: 'Documents',
        branch: true,
        selectable: false,
        children: [folder('f-handbook', 'Handbook'), folder('f-reviews', 'Reviews 2026')],
      },
    ],
  },
]

const wait = <T,>(value: T) => new Promise<T>((resolve) => setTimeout(() => resolve(value), 400))

function childrenAt(trail: readonly TreeNode[]): FakeNode[] {
  let level = TREE
  for (const step of trail) level = level.find((n) => n.id === step.id)?.children ?? []
  return level
}

function walk(nodes: FakeNode[], prefix: string[], out: { node: TreeNode; path: string }[]) {
  for (const node of nodes) {
    const path = [...prefix, node.name]
    if (node.selectable !== false) out.push({ node, path: path.join(' / ') })
    walk(node.children ?? [], path, out)
  }
  return out
}

function globToRegExp(glob: string) {
  const body = glob
    .replace(/[.+^${}()|[\]\\]/g, '\\$&')
    .replace(/\*/g, '.*')
    .replace(/\?/g, '.')
  return new RegExp(`^${body}$`, 'i')
}

function runSearch(
  term: string,
  mode: string,
  trail: readonly TreeNode[],
): Promise<TreeSearchResult> {
  const prefix = trail.map((n) => n.name)
  const all = walk(childrenAt(trail), prefix, [])
  const lower = term.toLowerCase()
  const test =
    mode === 'glob'
      ? (name: string) => globToRegExp(term).test(name)
      : mode === 'contains'
        ? (name: string) => name.toLowerCase().includes(lower)
        : (name: string) => name.toLowerCase().startsWith(lower)
  const matches = all.filter((m) => test(m.node.name))
  return wait({
    matches,
    notice:
      trail.length === 0
        ? 'Stopped after 200 folders visited. Open a site to search all of it.'
        : undefined,
  })
}

function Picker() {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set(['f-invoices']))
  return (
    <TreePicker
      label="Folders to sync"
      rootLabel="All sites"
      noun={{ one: 'folder', other: 'folders' }}
      load={(trail) => wait(childrenAt(trail))}
      search={{
        modes: [
          { value: 'prefix', label: 'Starts with' },
          { value: 'contains', label: 'Contains' },
          { value: 'glob', label: 'Pattern (glob)' },
        ],
        run: runSearch,
      }}
      selected={selected}
      onToggle={({ node }, on) =>
        wait(null).then(() =>
          setSelected((current) => {
            const next = new Set(current)
            if (on) next.add(node.id)
            else next.delete(node.id)
            return next
          }),
        )
      }
    />
  )
}

const meta = {
  title: 'Patterns/TreePicker',
  component: TreePicker,
  args: {
    label: 'Folders to sync',
    rootLabel: 'All sites',
    noun: { one: 'folder', other: 'folders' },
    load: () => Promise.resolve([]),
    selected: new Set<string>(),
    onToggle: () => undefined,
  },
  render: () => <Picker />,
} satisfies Meta<typeof TreePicker>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}
