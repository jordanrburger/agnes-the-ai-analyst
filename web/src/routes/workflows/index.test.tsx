import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LIST } from '../../features/workflows/testing/fixtures'
import { json, renderAt, requestsTo, stubFetch } from '../../features/workflows/testing/harness'

stubFetch()

function rowOf(title: string) {
  const row = screen.getByText(title).closest('tr')
  if (!row) throw new Error(`no row for ${title}`)
  return within(row)
}

describe('Workflows list', () => {
  it('shows each workflow with its owner, state and version', async () => {
    renderAt('/workflows')
    await screen.findByText('Support watch')
    const active = rowOf('Support watch')
    expect(active.getByText('You')).toBeInTheDocument()
    expect(active.queryByText('Active')).toBeNull()
    expect(active.getByText('Version 1 is active, 2 is saved')).toBeInTheDocument()
    const draft = rowOf('Weekly digest')
    expect(draft.getByText('Omar Other')).toBeInTheDocument()
    expect(draft.getByText('Draft')).toBeInTheDocument()
    expect(rowOf('Nightly sync').getByText('Paused')).toBeInTheDocument()
  })

  it('keeps asking for pages until every workflow is loaded', async () => {
    const full = Array.from({ length: 200 }, (_, n) => ({
      ...LIST[0]!,
      artifact_id: `bulk-${n}`,
      title: `Bulk ${n}`,
    }))
    renderAt('/workflows', {
      'GET /api/workflows': (req) =>
        json({ data: new URL(req.url).searchParams.get('offset') === '200' ? [LIST[1]] : full }),
    })
    await screen.findByText('Weekly digest')
    await waitFor(() => expect(requestsTo('GET', '/api/workflows')).toHaveLength(2))
  })
})
