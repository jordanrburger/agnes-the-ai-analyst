import type { Meta, StoryObj } from '@storybook/react-vite'
import { SectionTabs } from './SectionTabs'

const meta = {
  title: 'Patterns/SectionTabs',
  component: SectionTabs,
  args: {
    items: [
      { label: 'Users', href: '#users', active: true },
      { label: 'Groups', href: '#groups', active: false },
      { label: 'Access', href: '#access', active: false },
    ],
  },
} satisfies Meta<typeof SectionTabs>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const PipelineFlow: Story = {
  args: {
    items: [
      { label: 'Sources', href: '#sources', active: false, chain: true },
      { label: 'Tables', href: '#tables', active: false, chain: true },
      { label: 'Data packages', href: '#packages', active: true, chain: true },
      { label: 'Semantic sources', href: '#semantic', active: false },
    ],
  },
}

export const SingleTab: Story = {
  args: { items: [{ label: 'Overview', href: '#overview', active: true }] },
}

export const InPageViews: Story = {
  args: { onSelect: () => undefined },
}
