import type { Meta, StoryObj } from '@storybook/react-vite'
import { TRANSCRIPT_EVENTS, TRANSCRIPT_TURN_COSTS } from './fixtures/transcript'
import { TranscriptView } from './TranscriptView'

const meta = {
  title: 'Patterns/TranscriptView',
  component: TranscriptView,
  args: { events: TRANSCRIPT_EVENTS, turnCosts: TRANSCRIPT_TURN_COSTS },
} satisfies Meta<typeof TranscriptView>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Empty: Story = { args: { events: [] } }

export const NotLinkable: Story = { args: { linkable: false } }

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
}
