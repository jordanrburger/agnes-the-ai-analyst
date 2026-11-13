import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgnesSparkle } from './AgnesSparkle'
import { IconButton } from './IconButton'

const meta = {
  title: 'Patterns/AgnesSparkle',
  component: AgnesSparkle,
  parameters: {
    docs: {
      description: {
        component:
          "Agnes's mark: the sparkle drawn in the same blue-to-violet as the AI beam. Every control that opens or asks Agnes uses it in place of a plain sparkle icon, so Agnes reads the same everywhere (D74).",
      },
    },
  },
} satisfies Meta<typeof AgnesSparkle>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const InIconButton: Story = {
  render: () => (
    <IconButton label="Agnes" variant="invisible" size="icon-sm">
      <AgnesSparkle />
    </IconButton>
  ),
}
