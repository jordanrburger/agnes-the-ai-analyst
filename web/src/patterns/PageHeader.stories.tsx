import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { PageHeader } from './PageHeader'
import { PaneHostContext } from './PaneHost'

const meta = {
  title: 'Patterns/PageHeader',
  component: PageHeader,
  args: {
    eyebrow: 'Admin',
    title: 'Data packages',
    subtitle: 'Bundles of tables granted to groups as one unit.',
  },
} satisfies Meta<typeof PageHeader>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithBackAndActions: Story = {
  args: {
    back: { href: '#', label: 'All packages' },
    actions: <Button>New package</Button>,
  },
}

export const TitleOnly: Story = {
  args: { eyebrow: undefined, subtitle: undefined },
}

export const LongUnbrokenTitleOnPhone: Story = {
  args: {
    title: 'Technology_due_diligence_scoring_rubric_with_weights_and_red_flags_FINAL_v7',
    actions: <Button>New package</Button>,
  },
  decorators: [
    (Story) => (
      <div style={{ width: 375 }}>
        <Story />
      </div>
    ),
  ],
}

export const HostedInAPane: Story = {
  args: { actions: <Button>New package</Button> },
  decorators: [
    (Story) => (
      <PaneHostContext.Provider value={{ element: null }}>
        <Story />
      </PaneHostContext.Provider>
    ),
  ],
}
