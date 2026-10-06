import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { PageHeader } from './PageHeader'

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
