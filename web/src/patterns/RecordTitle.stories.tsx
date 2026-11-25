import type { Meta, StoryObj } from '@storybook/react-vite'
import { SplitPaneContext } from './PaneHost'
import { RecordTitle, SectionTitle } from './RecordTitle'

const meta = {
  title: 'Patterns/RecordTitle',
  component: RecordTitle,
  parameters: { layout: 'padded' },
  args: { children: 'Weekly revenue digest', variant: 'bar' },
} satisfies Meta<typeof RecordTitle>

export default meta
type Story = StoryObj<typeof meta>

export const Alone: Story = {
  parameters: {
    docs: {
      description: {
        story: 'A record shown on its own, on a phone or tablet: the title is the page h1.',
      },
    },
  },
  render: (args) => (
    <div>
      <RecordTitle {...args} />
      <SectionTitle variant="lead">Finance gets the agent</SectionTitle>
    </div>
  ),
}

export const BesideAList: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'The same record open beside a list: the list title is the h1, so the record title is an h2 and its section an h3. Nothing looks different.',
      },
    },
  },
  render: (args) => (
    <SplitPaneContext.Provider value={true}>
      <RecordTitle {...args} />
      <SectionTitle variant="lead">Finance gets the agent</SectionTitle>
    </SplitPaneContext.Provider>
  ),
}
