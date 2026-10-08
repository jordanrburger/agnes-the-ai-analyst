import type { Meta, StoryObj } from '@storybook/react-vite'
import { CopyValue } from './CopyValue'

const meta = {
  title: 'Patterns/CopyValue',
  component: CopyValue,
} satisfies Meta<typeof CopyValue>

export default meta
type Story = StoryObj<typeof meta>

const exampleCommand = 'agnes login --server https://agnes.example.com --token example-token'

function after<T>(ms: number, settle: () => T) {
  return new Promise<T>((resolve, reject) =>
    setTimeout(() => {
      try {
        resolve(settle())
      } catch (error) {
        reject(error)
      }
    }, ms),
  )
}

export const PlainValue: Story = {
  args: {
    id: 'redirect-url',
    label: 'Redirect URL to give the app',
    value: 'https://agnes.example.com/auth/mcp/callback',
  },
}

export const SecretValue: Story = {
  args: {
    id: 'client-secret',
    label: 'Client secret',
    value: 'example-client-secret-value',
    secret: true,
  },
}

export const ObtainOnClick: Story = {
  args: {
    label: 'Copy login command',
    obtain: () => after(800, () => exampleCommand),
  },
}

export const ObtainFails: Story = {
  args: {
    label: 'Copy login command',
    obtain: () =>
      after(800, () => {
        throw new Error('token_create_failed')
      }),
  },
}
