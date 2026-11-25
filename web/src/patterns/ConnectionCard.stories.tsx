import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { ConnectionCard, type ConnectionCardProps } from './ConnectionCard'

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

function ChangedLater(args: ConnectionCardProps) {
  const [outdated, setOutdated] = useState(false)
  return (
    <>
      <ConnectionCard {...args} outdated={outdated} />
      <Button type="button" variant="secondary" size="small" onClick={() => setOutdated(true)}>
        Replace the token from the CLI
      </Button>
    </>
  )
}

export const ChangedElsewhere: Story = {
  args: Connected.args,
  render: (args) => <ChangedLater {...args} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Manage' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Test connection' }))
    await expect(await canvas.findByText('Working')).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'Replace the token from the CLI' }))
    await expect(canvas.getByText('Key stored')).toBeInTheDocument()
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

export const WithActions: Story = {
  args: {
    title: 'Main provider',
    about: 'Anthropic. Used by Agnes’s own AI calls.',
    status: { tone: 'off', text: 'Key saved, not tested' },
    defaultOpen: true,
    facts: [{ label: 'Models', value: 'claude-sonnet-5-5' }],
    keyField: {
      label: 'AI key',
      stored: true,
      onSave: fn(async () => 'Saved.'),
    },
    actions: (
      <Button type="button" variant="secondary" size="small">
        Edit provider
      </Button>
    ),
    footer: (
      <Button type="button" variant="danger" size="small">
        Remove provider…
      </Button>
    ),
  },
}
