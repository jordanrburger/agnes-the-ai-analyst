import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LIST } from '../../features/workflows/testing/fixtures'
import { json, renderAt, stubFetch } from '../../features/workflows/testing/harness'

stubFetch()

const ADMIN = { id: 'u-admin', email: 'admin@example.com', isAdmin: true }

const JOB = {
  area: 'Data',
  label: 'Nightly sync job',
  name: 'sync',
  schedule: 'every 1h',
  last_run_at: null,
  last_result: null,
  last_failure: null,
}

describe('Service workflows list', () => {
  it('shows service workflows as cards like Workflows and keeps built-in jobs as a table below', async () => {
    renderAt(
      '/admin/service-workflows',
      {
        'GET /api/workflows': () =>
          json({ data: [{ ...LIST[0]!, title: 'Nightly export', instance: true }, LIST[1]!] }),
        'GET /api/admin/scheduler/jobs': () =>
          json({ reported: true, stale: false, seen_at: null, rows: [JOB] }),
      },
      ADMIN,
    )
    const card = (await screen.findByText('Nightly export')).closest('article')
    if (!card) throw new Error('no card for Nightly export')
    expect(screen.queryByText('Weekly digest')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Built-in jobs' })).toBeInTheDocument()
    expect(card.querySelector('a[href="/admin/service-workflows/wf-1"]')).not.toBeNull()
  })
})
