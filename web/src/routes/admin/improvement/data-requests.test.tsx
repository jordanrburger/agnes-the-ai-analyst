import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { bodyOf, json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const request = {
  id: 'dr_1',
  what: 'Marketing spend by channel',
  state: 'open',
  people: 3,
  reports: 4,
  created_at: '2026-10-20T09:00:00Z',
  updated_at: '2026-10-21T09:00:00Z',
  resolved_by: null,
  resolved_at: null,
  resolution_note: null,
  merged_into: null,
  added_table_ids: [],
}

function routes() {
  return {
    'GET /api/admin/data-requests': (req: Request) =>
      json({
        items: new URL(req.url).searchParams.get('state') === 'open' ? [request] : [],
        has_more: false,
      }),
    'POST /api/admin/data-requests/dr_1/resolution': () =>
      json({
        ...request,
        state: 'declined',
        resolution_note: 'Not tracked anywhere.',
        request_reports: [],
      }),
  }
}

describe('/admin/improvement/data-requests', () => {
  it('lists the open data requests', async () => {
    renderAt('/admin/improvement/data-requests', routes())
    expect(await screen.findByRole('link', { name: 'Marketing spend by channel' })).toBeTruthy()
  })

  it('declines a request with a note', async () => {
    renderAt('/admin/improvement/data-requests', routes())
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Resolve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Resolve this data request' }))
    await user.click(dialog.getByRole('radio', { name: /Declined/ }))
    await user.type(dialog.getByLabelText('Note'), 'Not tracked anywhere.')
    await user.click(dialog.getByRole('button', { name: 'Resolve' }))
    await waitFor(async () =>
      expect(await bodyOf('POST', '/api/admin/data-requests/dr_1/resolution')).toMatchObject({
        resolution: 'declined',
        note: 'Not tracked anywhere.',
      }),
    )
  })
})
