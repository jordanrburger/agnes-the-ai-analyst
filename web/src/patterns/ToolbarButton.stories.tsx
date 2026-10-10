import type { Meta, StoryObj } from '@storybook/react-vite'
import { Plus, SlidersHorizontal } from '@keboola/design/icons'
import { ToolbarButton } from './ToolbarButton'

const meta = {
  title: 'Patterns/ToolbarButton',
  component: ToolbarButton,
  args: { children: 'Filter', icon: <SlidersHorizontal aria-hidden size={16} /> },
} satisfies Meta<typeof ToolbarButton>

export default meta
type Story = StoryObj<typeof meta>

export const Resting: Story = {}

export const WithCount: Story = { args: { count: 2, active: true } }

export const IconOnly: Story = {
  args: { children: undefined, icon: <Plus aria-hidden size={16} />, 'aria-label': 'Add filter' },
}
