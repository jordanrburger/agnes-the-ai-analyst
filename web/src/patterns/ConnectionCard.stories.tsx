import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { ConnectionCard } from './ConnectionCard'

const meta = {
  title: 'Patterns/ConnectionCard',
  component: ConnectionCard,
  args: {
    id: 'card-chat',
    title: 'Chat key',
    about: 'Chat uses its own AI key, separate from the main AI key.',
    status: { tone: 'off', text: 'Not set up' },
    keyField: {
      label: 'Anthropic key for chat',
      stored: false,
      hint: 'Chat starts using a new key after Agnes restarts.',
      onSave: fn(async () => 'Saved. Chat starts using it after Agnes restarts.'),
    },
    test: {
      label: 'Test the key',
      blockedReason: 'Add a key first.',
      run: fn(async () => ({ ok: true, text: 'The key works.' })),
    },
  },
} satisfies Meta<typeof ConnectionCard>

export default meta
type Story = StoryObj<typeof meta>

export const NotSetUp: Story = {}

export const Connected: Story = {
  args: {
    status: { tone: 'ok', text: 'Key stored' },
    facts: [{ label: 'Keboola address', value: 'https://connection.example.com' }],
    keyField: {
      label: 'Storage token',
      stored: true,
      onSave: fn(async () => 'Saved.'),
      onRemove: fn(async () => 'Removed.'),
    },
    test: { run: fn(async () => ({ ok: true, text: 'Agnes reached Keboola.' })) },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Manage' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Test connection' }))
    await expect(await canvas.findByText(/Agnes reached Keboola/)).toBeInTheDocument()
  },
}

export const SetOnTheServer: Story = {
  args: {
    status: { tone: 'ok', text: 'Key stored' },
    defaultOpen: true,
    keyField: {
      label: 'Storage token',
      stored: true,
      lockedReason: 'Set on the server (KEBOOLA_STORAGE_TOKEN). Ask whoever runs it to change it.',
      onSave: fn(async () => 'Saved.'),
    },
  },
}

export const NotAvailable: Story = {
  args: {
    unavailable: 'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.',
  },
}
