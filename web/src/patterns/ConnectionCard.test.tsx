import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ConnectionCard, type ConnectionCardProps } from './ConnectionCard'

function props(over: Partial<ConnectionCardProps> = {}): ConnectionCardProps {
  return {
    id: 'card-x',
    title: 'Chat key',
    about: 'Chat uses its own key.',
    status: { tone: 'warn', text: 'Key missing' },
    keyField: {
      label: 'Anthropic key for chat',
      stored: false,
      onSave: vi.fn().mockResolvedValue('Saved.'),
    },
    test: { run: vi.fn().mockResolvedValue({ ok: true, text: 'The key works.' }) },
    ...over,
  }
}

describe('ConnectionCard', () => {
  it('starts compact when simply not set up', () => {
    render(<ConnectionCard {...props({ status: { tone: 'off', text: 'Not set up' } })} />)
    expect(screen.getByLabelText('Anthropic key for chat')).not.toBeVisible()
    expect(screen.getByRole('button', { name: 'Set up' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('starts open while it needs something and compact once it works', () => {
    const { unmount } = render(<ConnectionCard {...props()} />)
    expect(screen.getByLabelText('Anthropic key for chat')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveAttribute('aria-expanded', 'true')
    unmount()
    render(<ConnectionCard {...props({ status: { tone: 'ok', text: 'Working' } })} />)
    expect(screen.getByLabelText('Anthropic key for chat')).not.toBeVisible()
    expect(screen.getByRole('button', { name: 'Manage' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('saves a key, clears the field, then tests it by itself', async () => {
    const onSave = vi.fn().mockResolvedValue('Saved.')
    const run = vi.fn().mockResolvedValue({ ok: true, text: 'The key works.' })
    render(
      <ConnectionCard
        {...props({
          keyField: { label: 'Anthropic key for chat', stored: false, onSave },
          test: { run },
        })}
      />,
    )
    const field = screen.getByLabelText('Anthropic key for chat')
    expect(screen.getByRole('button', { name: 'Save key' })).toBeDisabled()
    await userEvent.type(field, 'sk-ant-123')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(onSave).toHaveBeenCalledWith('sk-ant-123')
    await waitFor(() => expect(field).toHaveValue(''))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(1))
    expect(await screen.findByText(/The key works/)).toBeInTheDocument()
    expect(screen.getByText('Working')).toBeInTheDocument()
    expect(screen.queryByText('Saved.')).toBeNull()
  })

  it('checks a pasted value before saving it', async () => {
    const onSave = vi.fn()
    render(
      <ConnectionCard
        {...props({
          keyField: {
            label: 'Storage token',
            stored: false,
            onSave,
            validate: (v) => (v.startsWith('{') ? 'That looks like a Google key file.' : undefined),
          },
        })}
      />,
    )
    await userEvent.type(screen.getByLabelText('Storage token'), '{{"type":1}')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(screen.getByText('That looks like a Google key file.')).toBeInTheDocument()
    expect(onSave).not.toHaveBeenCalled()
  })

  it('shows a refusal in plain words and keeps what was typed', async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("That isn't a Google service account key."))
    render(<ConnectionCard {...props({ keyField: { label: 'Key', stored: false, onSave } })} />)
    await userEvent.type(screen.getByLabelText('Key'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText("That isn't a Google service account key.")).toBeInTheDocument()
    expect(screen.getByLabelText('Key')).toHaveValue('nope')
  })

  it('forgets a pasted key when the card is hidden', async () => {
    render(<ConnectionCard {...props()} />)
    await userEvent.type(screen.getByLabelText('Anthropic key for chat'), 'sk-ant-secret')
    await userEvent.click(screen.getByRole('button', { name: 'Hide' }))
    await userEvent.click(screen.getByRole('button', { name: /Set up|Manage|Fix/ }))
    expect(screen.getByLabelText('Anthropic key for chat')).toHaveValue('')
  })

  it('shows a test result for this visit until the settings change elsewhere', async () => {
    const run = vi.fn().mockResolvedValue({ ok: false, text: 'Keboola turned the key down.' })
    const card = (outdated: boolean) => (
      <ConnectionCard
        {...props({
          status: { tone: 'off', text: 'Key saved, not tested' },
          defaultOpen: true,
          test: { run },
          outdated,
        })}
      />
    )
    const { rerender } = render(card(false))
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText(/Keboola turned the key down/)).toBeInTheDocument()
    expect(screen.getByText('Test failed')).toBeInTheDocument()
    rerender(card(true))
    expect(screen.getByText('Key saved, not tested')).toBeInTheDocument()
    expect(screen.queryByText(/Keboola turned the key down/)).not.toBeInTheDocument()
  })

  it('blocks the test with a reason until it can run', () => {
    render(
      <ConnectionCard {...props({ test: { blockedReason: 'Add a key first.', run: vi.fn() } })} />,
    )
    expect(screen.getByRole('button', { name: 'Test connection' })).toBeDisabled()
    expect(screen.getByText('Add a key first.')).toBeInTheDocument()
  })

  it('saves an address on its own', async () => {
    const onSave = vi.fn().mockResolvedValue('Saved.')
    render(
      <ConnectionCard
        {...props({
          fields: [{ label: 'Keboola address', value: '', onSave }],
          keyField: undefined,
        })}
      />,
    )
    await userEvent.type(screen.getByLabelText('Keboola address'), 'https://connection.example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave).toHaveBeenCalledWith('https://connection.example.com')
  })

  it('asks before removing a stored key', async () => {
    const onRemove = vi.fn().mockResolvedValue('Removed.')
    render(
      <ConnectionCard
        {...props({
          defaultOpen: true,
          test: undefined,
          keyField: {
            label: 'Storage token',
            stored: true,
            onSave: vi.fn(),
            onRemove,
            removeNote: 'Agnes stops reading it.',
          },
        })}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Remove key…' }))
    const dialog = screen.getByRole('dialog', { name: 'Remove Storage token?' })
    expect(dialog).toHaveTextContent('Agnes stops reading it.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove key' }))
    await waitFor(() => expect(onRemove).toHaveBeenCalled())
    expect(await screen.findByText('Removed.')).toBeInTheDocument()
  })

  it('shows why a key from the server cannot be changed here', () => {
    render(
      <ConnectionCard
        {...props({
          defaultOpen: true,
          keyField: {
            label: 'Storage token',
            stored: true,
            lockedReason: 'Set on the server.',
            onSave: vi.fn(),
          },
        })}
      />,
    )
    expect(screen.getByText('Set on the server.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Save key|Replace key/ })).toBeNull()
  })

  it('holds several keys under one status, each saved and removed on its own', async () => {
    const saveBot = vi.fn().mockResolvedValue('Saved.')
    const removeSigning = vi.fn().mockResolvedValue('Removed.')
    render(
      <ConnectionCard
        {...props({
          title: 'Slack',
          test: undefined,
          keyField: undefined,
          keyFields: [
            { label: 'Bot token', stored: false, onSave: saveBot },
            { label: 'Signing secret', stored: true, onSave: vi.fn(), onRemove: removeSigning },
          ],
        })}
      />,
    )
    await userEvent.type(screen.getByLabelText('Bot token'), 'xoxb-1')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save key' })[0] as HTMLElement)
    expect(saveBot).toHaveBeenCalledWith('xoxb-1')
    await userEvent.click(screen.getByRole('button', { name: 'Remove Signing secret…' }))
    const dialog = screen.getByRole('dialog', { name: 'Remove Signing secret?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove key' }))
    await waitFor(() => expect(removeSigning).toHaveBeenCalled())
  })
})
