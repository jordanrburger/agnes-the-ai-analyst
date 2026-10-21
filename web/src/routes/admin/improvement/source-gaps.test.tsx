import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import {
  bodyOf,
  followLink,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../features/improvement/testing/harness'

stubFetch()

const conversationGap = proposal({
  id: 'prop_gap',
  target_kind: 'source_gap',
  title: 'won deals count',
  statement: 'Exclude Closed Lost stages when counting won deals.',
})

function routes() {
  return {
    'GET /api/memory/proposals': (req: Request) => {
      const query = new URL(req.url).searchParams
      if (query.get('target_kind') === 'semantic_model')
        return json({ proposals: [], status_counts: { unverified: 3, verified: 1, applied: 1 } })
      return json({ proposals: query.get('status') === 'unverified' ? [conversationGap] : [] })
    },
    'POST /api/memory/proposals/prop_gap/promotion': () =>
      json({ ...conversationGap, target_kind: 'memory', evidence: [], verification: null }),
  }
}

describe('/admin/improvement/source-gaps', () => {
  it('links to the semantic-layer edits in Review instead of listing them', async () => {
    renderAt('/admin/improvement/source-gaps', routes())
    const waiting = await screen.findByRole('link', {
      name: '4 semantic-layer edits wait in Review →',
    })
    const applied = screen.getByRole('link', { name: '1 semantic-layer edit was applied →' })
    expect(waiting.getAttribute('href')).toBe(
      '/admin/improvement?f=%7B%22target%22%3A%5B%22Semantic+layer%22%5D%7D',
    )
    expect(applied.getAttribute('href')).toBe(
      '/admin/improvement?f=%7B%22target%22%3A%5B%22Semantic+layer%22%5D%7D&view=applied',
    )
  })

  it('lists a source gap found in conversation, linking to it', async () => {
    const router = renderAt('/admin/improvement/source-gaps', routes())
    expect(await followLink(router, 'won deals count')).toBe(
      '/admin/improvement/proposals/prop_gap',
    )
  })

  it('promotes a source gap into memory from its row', async () => {
    renderAt('/admin/improvement/source-gaps', routes())
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Promote' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Promote this source gap' }))
    await user.click(dialog.getByRole('button', { name: 'Promote' }))
    await waitFor(async () =>
      expect(await bodyOf('POST', '/api/memory/proposals/prop_gap/promotion')).toMatchObject({
        to: 'memory',
        statement: 'Exclude Closed Lost stages when counting won deals.',
      }),
    )
  })
})
