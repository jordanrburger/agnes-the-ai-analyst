import { Badge, Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { FactList } from './FactList'
import { SectionCard } from './SectionCard'

const meta = {
  title: 'Patterns/SectionCard',
  component: SectionCard,
  args: {
    id: 'overview',
    title: 'Overview',
    children: (
      <FactList
        facts={[
          { label: 'Owner', value: 'jane.doe@example.com' },
          { label: 'Query mode', value: 'local' },
          { label: 'Rows', value: '1,284,310' },
        ]}
      />
    ),
  },
} satisfies Meta<typeof SectionCard>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithBadges: Story = {
  args: {
    title: 'Sales orders',
    badges: (
      <>
        <Badge color="green">Synced</Badge>
        <Badge color="gray-inverse">local</Badge>
      </>
    ),
  },
}

export const WithMetaAndActions: Story = {
  args: {
    id: 'access',
    title: 'Access',
    meta: 'Granted to Finance and Marketing analytics',
    actions: (
      <Button variant="secondary" size="small" onClick={fn()}>
        Manage access
      </Button>
    ),
  },
}

export const WithDescription: Story = {
  args: {
    id: 'groups',
    title: 'Groups',
    meta: '12 groups',
    description: 'Everything you can reach is granted to a group you belong to.',
  },
}

export const Danger: Story = {
  args: {
    id: 'danger-zone',
    title: 'Danger zone',
    tone: 'danger',
    children: <p>Deleting this dataset removes it from every data package that includes it.</p>,
    actions: (
      <Button variant="danger" size="small" onClick={fn()}>
        Delete dataset
      </Button>
    ),
  },
}

export const Collapsed: Story = {
  args: {
    title: 'Advanced settings',
    meta: 'Rarely changed after setup',
    collapsible: 'closed',
  },
}

export const WithoutDivider: Story = {
  args: { title: 'About this package', divider: false },
}

export const CollapsedWithoutDivider: Story = {
  args: { title: 'Advanced settings', collapsible: 'closed', divider: false },
}

export const Compact: Story = {
  args: { id: 'about', title: 'About', density: 'compact', collapsible: 'open' },
  decorators: [
    (Story) => (
      <div style={{ width: 296 }}>
        <Story />
      </div>
    ),
  ],
}
