import type { Meta, StoryObj } from '@storybook/react-vite'
import { FeatureOff } from './FeatureOff'

const meta = {
  title: 'Patterns/FeatureOff',
  component: FeatureOff,
  args: {
    name: 'Decisions',
    what: 'One log of the decisions your company made, who made them and why.',
  },
} satisfies Meta<typeof FeatureOff>

export default meta
type Story = StoryObj<typeof meta>

export const Member: Story = {}

export const MemberWithSupport: Story = { args: { askHref: 'mailto:data-team@example.com' } }

export const Admin: Story = {
  args: { settingHref: '/admin/server-config/knowledge#setting-company-decisions-enabled' },
}
