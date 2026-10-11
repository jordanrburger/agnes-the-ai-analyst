import type { Meta, StoryObj } from '@storybook/react-vite'
import { FitGuide } from './FitGuide'

const meta = {
  title: 'Patterns/FitGuide',
  component: FitGuide,
  args: {
    fits: [
      'Pipeline, win rate and sales cycle questions',
      'Finding the owner or contacts for an account',
      'Counting customers or prospects by segment or region',
    ],
    misfits: [
      'Recognized revenue or invoices. Use Billing instead.',
      'Product usage. Use Product telemetry instead.',
    ],
  },
} satisfies Meta<typeof FitGuide>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const FitsOnly: Story = { args: { misfits: [] } }

export const WithLinks: Story = {
  args: {
    misfits: [
      <>
        Recognized revenue or invoices. Use <a href="#billing">Billing</a> instead.
      </>,
      'Product usage. Use Product telemetry instead.',
    ],
  },
}
