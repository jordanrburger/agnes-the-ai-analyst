import { useQueryClient } from '@tanstack/react-query'
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  expectAtField,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { adminAgentsApi } from './api'
import { useShareDecisions } from './decisions'
import type { AdminAgentPendingShare, AdminAgentRow } from './types'

const routes = stubRoutes()

const REQUEST: AdminAgentPendingShare = {
  group: 'Sales',
  is_everyone: false,
  request_id: 'r1',
  requested_by_owner: true,
  severity: 'low',
  severity_reasons: [],
}

const ROW: AdminAgentRow = {
  asking: 0,
  failed: false,
  id: 'a1',
  is_default: false,
  live_tokens: 0,
  name: 'Revenue helper',
  owner_name: 'Dana Novak',
  owner_state: 'active',
  pending_shares: [REQUEST],
  reach: {
    collections: 0,
    connections: 0,
    connections_mode: 'selected',
    items: [],
    kind: 'narrowed',
    knowledge: 0,
    knowledge_names: [],
    memory_domains: 0,
    memory_mode: 'selected',
    packages: 0,
    plugin_names: [],
    plugins: 0,
    plugins_mode: 'selected',
    skills: 0,
    tables_mode: 'selected',
  },
  role: 'agent',
  run_health_known: false,
  running: false,
  shares: [],
  shares_known: true,
  status: 'active',
  stuck: false,
  tokens_known: false,
}

const toast = vi.fn()

const Harness = () => {
  const { actions, dialogs } = useShareDecisions({
    client: adminAgentsApi(createApiClient('csrf-test', 'http://localhost')),
    queryClient: useQueryClient(),
    queryKey: ['admin-agents'],
    toast,
  })
  return (
    <>
      <button type="button" onClick={() => actions.onDecline(ROW, REQUEST)}>
        Decline
      </button>
      {dialogs}
    </>
  )
}

async function decline(reason: string) {
  const user = userEvent.setup()
  renderWithQuery(<Harness />)
  await user.click(screen.getByRole('button', { name: 'Decline' }))
  await user.type(await screen.findByLabelText(/^Reason \(optional\)/), reason)
  await user.click(screen.getByRole('button', { name: 'Decline' }))
}

describe('agent share decline dialog', () => {
  it('shows a refusal about the reason under the reason', async () => {
    routes.set('PATCH /api/admin/share-requests/r1', () =>
      fieldRefusal('note', 'String should have at most 500 characters'),
    )
    await decline('Too broad')
    await expectAtField(
      screen.getByLabelText(/^Reason \(optional\)/),
      'String should have at most 500 characters.',
    )
    expect(toast).not.toHaveBeenCalled()
  })

  it('keeps a refusal that names no field in the dialog, readable', async () => {
    routes.set('PATCH /api/admin/share-requests/r1', () =>
      json({ detail: 'invalid_decision: must be one of approve, reject' }, 400),
    )
    await decline('Too broad')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not save the decision: The server did not accept that. Check what you entered and try again. Nothing was changed.',
    )
  })
})
