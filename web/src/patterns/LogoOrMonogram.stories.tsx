import type { Meta, StoryObj } from '@storybook/react-vite'
import { LogoOrMonogram } from './LogoOrMonogram'

const meta = {
  title: 'Patterns/LogoOrMonogram',
  component: LogoOrMonogram,
  args: {
    name: 'Fetch',
    seed: 'fetch',
  },
} satisfies Meta<typeof LogoOrMonogram>

export default meta
type Story = StoryObj<typeof meta>

export const Monogram: Story = {}

export const TwoWordMonogram: Story = {
  args: { name: 'Google Drive', seed: 'google-drive' },
}

export const Large: Story = {
  args: { name: 'Linear', seed: 'linear', size: 48 },
}

export const BrokenImageFallsBack: Story = {
  args: { name: 'Notion', seed: 'notion', src: '/missing-logo.svg' },
}
