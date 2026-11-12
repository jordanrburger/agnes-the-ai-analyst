import type { Meta, StoryObj } from '@storybook/react-vite'
import { Pencil } from '@keboola/design/icons'
import { IconButton, InfoTip } from './IconButton'

const meta = {
  title: 'Patterns/IconButton',
  component: IconButton,
  args: {
    label: 'Edit the description',
    variant: 'secondary',
    size: 'small',
    children: <Pencil aria-hidden size={14} />,
  },
} satisfies Meta<typeof IconButton>

export default meta
type Story = StoryObj<typeof meta>

export const Resting: Story = {}

export const WithText: Story = {
  args: { label: 'Show details and the deploy log', children: 'Details' },
}

export const TooltipOverridesLabel: Story = {
  args: { label: 'More for Sales Watch', tooltip: 'More actions' },
}

export const Info: Story = {
  render: () => (
    <span>
      Data identity <InfoTip label="What is data identity?">Who the app reads data as.</InfoTip>
    </span>
  ),
}
