import type { Meta, StoryObj } from '@storybook/react-vite'
import { AskPalette } from './AskPalette'

const meta = {
  title: 'Patterns/AskPalette',
  component: AskPalette,
  args: { open: true, onClose: () => {}, onSubmit: () => {} },
} satisfies Meta<typeof AskPalette>

export default meta
type Story = StoryObj<typeof meta>

export const Open: Story = {}
