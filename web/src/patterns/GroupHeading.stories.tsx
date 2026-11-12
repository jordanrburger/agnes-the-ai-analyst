import type { Meta, StoryObj } from '@storybook/react-vite'
import { GroupHeading } from './GroupHeading'

const meta = {
  title: 'Patterns/GroupHeading',
  component: GroupHeading,
  args: { label: 'Today', count: 3 },
} satisfies Meta<typeof GroupHeading>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithHint: Story = {
  args: { label: 'Data packages', count: 6, hint: 'Governed data you can query.' },
}

export const Stacked: Story = {
  render: () => (
    <div>
      <GroupHeading label="Today" count={1} />
      <p>Which region sells more</p>
      <GroupHeading label="Yesterday" count={7} />
      <p>Summarize a document</p>
    </div>
  ),
}
