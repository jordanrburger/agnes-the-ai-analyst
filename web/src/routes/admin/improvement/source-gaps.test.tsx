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
  it('links to the semantic-layer edits waiting in Review instead of listing them', async () => {
    const router = renderAt('/admin/improvement/source-gaps', routes())
    await userEvent.setup().click(await screen.findByRole('link', { name: /^4 .*wait in Review/ }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/improvement'))
    expect(router.state.location.search).toMatchObject({ f: { target: ['Semantic layer'] } })
  })

  it('links to the applied semantic-layer edits', async () => {
    const router = renderAt('/admin/improvement/source-gaps', routes())
    await userEvent.setup().click(await screen.findByRole('link', { name: /^1 .*applied/ }))
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({
        view: 'applied',
        f: { target: ['Semantic layer'] },
      }),
    )
  })

  it('still links to Review when the semantic-layer counts fail to load', async () => {
    renderAt('/admin/improvement/source-gaps', {
      ...routes(),
      'GET /api/memory/proposals': (req: Request) =>
        new URL(req.url).searchParams.get('target_kind') === 'semantic_model'
          ? json({ detail: 'down' }, 503)
          : json({ proposals: [] }),
    })
    expect(await screen.findByRole('link', { name: /Open them in Review/ })).toBeTruthy()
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
