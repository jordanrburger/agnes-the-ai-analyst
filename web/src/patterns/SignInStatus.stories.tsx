import type { Meta, StoryObj } from '@storybook/react-vite'
import { SignInStatus } from './SignInStatus'

const meta = {
  title: 'Patterns/SignInStatus',
  component: SignInStatus,
  parameters: { layout: 'padded' },
  args: { state: 'needed' },
} satisfies Meta<typeof SignInStatus>

export default meta
type Story = StoryObj<typeof meta>

export const Playground: Story = {}

export const EveryState: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A personal connection’s sign-in as one pill everywhere: amber when it needs the user, green when connected. `quiet` hides Connected in a list.',
      },
    },
  },
  render: () => (
    <div style={{ display: 'grid', gap: 12 }}>
      <SignInStatus state="needed" />
      <SignInStatus state="expired" />
      <SignInStatus state="connected" />
    </div>
  ),
}
