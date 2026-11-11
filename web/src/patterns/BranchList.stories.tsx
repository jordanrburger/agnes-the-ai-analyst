import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { BranchItem, BranchList, useBranchTabIndex } from './BranchList'
import { ListRow } from './ListRow'

const TOPICS = ['Weekly revenue check', 'Churn in the CZ segment', 'Pipeline for Q4']

const meta = {
  title: 'Patterns/BranchList',
  component: BranchList,
  args: { label: 'Topics with Revenue analyst', children: null },
} satisfies Meta<typeof BranchList>

export default meta
type Story = StoryObj<typeof meta>

const Tree = ({ current }: { current: number | null }) => (
  <div style={{ width: 320 }}>
    <BranchList label="Topics with Revenue analyst">
      {TOPICS.map((title, i) => (
        <BranchItem key={title} current={i === current}>
          <ListRow href="#" title={title} clamp={1} selected={i === current} />
        </BranchItem>
      ))}
      <BranchItem>
        <ListRow href="#" title="+ New topic" clamp={1} />
      </BranchItem>
    </BranchList>
  </div>
)

export const ActiveChild: Story = { render: () => <Tree current={1} /> }

export const NothingActive: Story = { render: () => <Tree current={null} /> }

export const PassingThrough: Story = {
  render: () => (
    <div style={{ width: 320 }}>
      <BranchList label="Topics">
        <BranchItem through>
          <p style={{ margin: 0, padding: '8px 0' }}>A search field the line runs past</p>
        </BranchItem>
        <BranchItem current>
          <ListRow href="#" title="Weekly revenue check" clamp={1} selected />
        </BranchItem>
      </BranchList>
    </div>
  ),
}

const ORG: Record<string, string[]> = {
  Ana: ['Ben', 'Cleo'],
  Ben: ['Dan'],
  Cleo: [],
  Dan: [],
  Eva: [],
}

function TreeCard({ name }: { name: string }) {
  const tabIndex = useBranchTabIndex()
  return <ListRow card href="#" title={name} tabIndex={tabIndex} />
}

function Node({
  name,
  level,
  index,
  size,
  open,
}: {
  name: string
  level: number
  index: number
  size: number
  open: ReadonlySet<string>
}) {
  const kids = ORG[name] ?? []
  const expanded = kids.length > 0 ? open.has(name) : undefined
  return (
    <BranchItem
      tree={{ key: name, label: name, level, setSize: size, posInSet: index + 1, expanded }}
    >
      <TreeCard name={name} />
      {expanded && (
        <BranchList label={`Under ${name}`} tree="group">
          {kids.map((kid, at) => (
            <Node
              key={kid}
              name={kid}
              level={level + 1}
              index={at}
              size={kids.length}
              open={open}
            />
          ))}
        </BranchList>
      )}
    </BranchItem>
  )
}

function KeyboardTreeDemo() {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set(['Ana']))
  const top = ['Ana', 'Eva']
  return (
    <div style={{ width: 360 }}>
      <BranchList
        tree="root"
        label="Reporting lines"
        active="Ana"
        onExpand={(key, next) =>
          setOpen((prev) => {
            const out = new Set(prev)
            if (next) out.add(key)
            else out.delete(key)
            return out
          })
        }
      >
        {top.map((name, index) => (
          <Node key={name} name={name} level={1} index={index} size={top.length} open={open} />
        ))}
      </BranchList>
    </div>
  )
}

export const KeyboardTree: Story = { render: () => <KeyboardTreeDemo /> }
