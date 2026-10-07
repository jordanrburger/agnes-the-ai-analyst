import type { Meta, StoryObj } from '@storybook/react-vite'
import { CopyValue } from './CopyValue'

const meta = {
  title: 'Patterns/CopyValue',
  component: CopyValue,
  args: {
    id: 'redirect-url',
    label: 'Redirect URL to give the app',
    value: 'https://agnes.example.com/auth/mcp/callback',
  },
} satisfies Meta<typeof CopyValue>

export default meta
type Story = StoryObj<typeof meta>

export const PlainValue: Story = {}

export const SecretValue: Story = {
  args: {
    id: 'client-secret',
    label: 'Client secret',
    value: 'example-client-secret-value',
    secret: true,
  },
}
