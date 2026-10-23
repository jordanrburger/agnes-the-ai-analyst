import type { Meta, StoryObj } from '@storybook/react-vite'
import { BranchItem, BranchList } from './BranchList'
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
