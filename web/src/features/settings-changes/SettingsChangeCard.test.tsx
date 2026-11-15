import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { SettingsChange, SettingsChangesClient } from './api'
import { SettingsChangeCard } from './SettingsChangeCard'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: { success: vi.fn(), error: vi.fn() },
}))

const pending: SettingsChange = {
  id: 'c1',
  agent_id: 'a1',
  agent_name: 'Reporter',
  changes: [],
  confirm_in_chat: false,
  created_at: '2026-11-15T08:00:00Z',
  critical: false,
  ignored: [],
  origin: 'agent',
  revealed: [],
  status: 'pending',
  undoable: false,
}

const changedSince = () =>
  new ApiError('x', 409, [], { code: 'changed_since', message: 'changed' }, undefined, undefined)

describe('SettingsChangeCard', () => {
  it.each(['confirm', 'decline'] as const)(
    'hides Apply and Decline once %s answers 409 changed_since',
    async (action) => {
      const client = {
        detail: vi.fn().mockResolvedValue(pending),
        confirm: vi.fn().mockRejectedValue(changedSince()),
        decline: vi.fn().mockRejectedValue(changedSince()),
      } as unknown as SettingsChangesClient
      render(
        <QueryClientProvider client={new QueryClient()}>
          <SettingsChangeCard client={client} changeId="c1" />
        </QueryClientProvider>,
      )
      fireEvent.click(
        await screen.findByRole('button', {
          name: action === 'confirm' ? 'Apply change' : 'Decline',
        }),
      )
      await waitFor(() =>
        expect(
          screen.getByText('Changed since this was proposed. Ask the agent again.'),
        ).toBeTruthy(),
      )
      expect(screen.queryByRole('button', { name: 'Apply change' })).toBeNull()
      expect(screen.queryByRole('button', { name: 'Decline' })).toBeNull()
    },
  )
})
