import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { SettingsChange, SettingsChangesClient } from './api'
import { SettingsChangeCard } from './SettingsChangeCard'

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
          name: action === 'confirm' ? /^Apply/ : 'Decline',
        }),
      )
      await waitFor(() => expect(screen.queryByRole('button', { name: /^Apply/ })).toBeNull())
      expect(screen.queryByRole('button', { name: 'Decline' })).toBeNull()
    },
  )

  it.each([
    [false, 0],
    [true, 1],
  ])(
    'refreshes the agent for an applied change only when it arrived live (%s)',
    async (live, n) => {
      const client = {
        detail: vi.fn().mockResolvedValue({ ...pending, status: 'applied' }),
      } as unknown as SettingsChangesClient
      const queryClient = new QueryClient()
      const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
      render(
        <QueryClientProvider client={queryClient}>
          <SettingsChangeCard client={client} changeId="c1" live={live} />
        </QueryClientProvider>,
      )
      await waitFor(() =>
        expect(queryClient.getQueryData(['settings-changes', 'c1'])).toBeDefined(),
      )
      await new Promise((resolve) => setTimeout(resolve, 0))
      const refreshes = invalidate.mock.calls.filter(
        ([filters]) => JSON.stringify(filters?.queryKey) === '["agents-index"]',
      )
      expect(refreshes).toHaveLength(n)
    },
  )
})
