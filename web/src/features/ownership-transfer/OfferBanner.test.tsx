import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Providers, currentApi, json, stubApi } from '../notifications/panels/testSupport'
import type { OwnershipOffer } from './api'
import { OfferBanner } from './OfferBanner'

afterEach(() => vi.unstubAllGlobals())

const OFFER: OwnershipOffer = {
  id: 'tr_1',
  artifact_id: 'art_7',
  artifact_title: 'Q3 revenue plan',
  from_user: { id: 'u_owner', name: 'Olga Petrova', email: 'olga@example.com' },
  to_user: { id: 'u_ada', name: 'Ada Lovelace', email: 'ada@example.com' },
  message: 'Yours now',
  status: 'pending',
  close_reason: null,
  created_at: '2026-11-10T09:00:00Z',
  decided_at: null,
  target_can_open: true,
}

describe('OfferBanner', () => {
  it('shows the failure in a danger note and keeps the offer actionable', async () => {
    stubApi({
      'POST /api/artifact-ownership-transfers/tr_1/decline': () =>
        json({ detail: { error: 'transfer_closed' } }, 409),
    })
    const user = userEvent.setup()
    render(
      <Providers>
        <OfferBanner api={currentApi()} artifactId="art_7" offer={OFFER} />
      </Providers>,
    )
    expect(screen.getByText(/Olga Petrova offers you ownership/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Decline' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This offer was already answered, cancelled or replaced.',
    )
  })

  it('names the artifact and quotes the message on the viewer page', () => {
    stubApi({})
    render(
      <Providers>
        <OfferBanner api={currentApi()} artifactId="art_7" offer={OFFER} look="page" />
      </Providers>,
    )
    expect(screen.getByText('Olga Petrova offers you ownership of Q3 revenue plan')).toBeVisible()
    expect(screen.getByText(/“Yours now”/)).toBeVisible()
    expect(screen.getByText(/Nothing changes until you accept\./)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeVisible()
  })
})
