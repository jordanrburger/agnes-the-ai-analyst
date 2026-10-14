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

const semanticFinding = proposal({
  target_kind: 'semantic_model',
  semantic: {
    model_id: 'sm_1',
    address: 'orders.status',
    op: 'replace_text',
    base_text: '',
    current_text: '',
    new_text: 'N/A means unknown',
    probe_verdict: 'confirmed',
    probe_reason: null,
    supersedes_memory_item_ids: [],
  },
})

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
      if (query.get('target_kind') !== 'source_gap') return json({ proposals: [semanticFinding] })
      return json({ proposals: query.get('status') === 'unverified' ? [conversationGap] : [] })
    },
    'GET /api/admin/semantic-annotations': () => json({ annotations: [] }),
    'POST /api/memory/proposals/prop_gap/promotion': () =>
      json({ ...conversationGap, target_kind: 'memory', evidence: [], verification: null }),
  }
}

describe('/admin/improvement/source-gaps', () => {
  it('lists an open semantic-layer finding, linking to its proposal', async () => {
    const router = renderAt('/admin/improvement/source-gaps', routes())
    expect(await followLink(router, 'orders.status')).toBe('/admin/improvement/proposals/prop_1')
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
