import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Providers, currentApi, json, stubApi } from '../../notifications/panels/testSupport'
import type { OwnershipOffer } from '../../ownership-transfer/api'
import { OfferOwnership } from './OtherSections'

afterEach(() => vi.unstubAllGlobals())

const OFFER: OwnershipOffer = {
  id: 'tr_1',
  artifact_id: 'art_7',
  artifact_title: 'Finance handbook',
  from_user: { id: 'u_me', name: 'Kristina Kuzina', email: 'kristina@example.com' },
  to_user: { id: 'u_j', name: 'Jakub Král', email: 'jakub@example.com' },
  message: '',
  status: 'pending',
  close_reason: null,
  created_at: new Date().toISOString(),
  decided_at: null,
  target_can_open: true,
}

describe('OfferOwnership', () => {
  it('lets the owner open the offer dialog with the four facts', async () => {
    stubApi({})
    const user = userEvent.setup()
    render(
      <Providers>
        <OfferOwnership
          api={currentApi()}
          id="art_7"
          ownerId="u_me"
          offer={null}
          canOffer
          brand="Agnes"
        />
      </Providers>,
    )
    await user.click(screen.getByRole('button', { name: 'Offer ownership…' }))
    expect(await screen.findByText('Nothing changes until the new owner accepts.')).toBeVisible()
    expect(screen.getByText('You stay as an Editor.')).toBeVisible()
  })

  it('shows one waiting row and cancels the offer', async () => {
    const calls = stubApi({
      'POST /api/artifact-ownership-transfers/tr_1/cancel': () =>
        json({ ...OFFER, status: 'cancelled' }),
    })
    const user = userEvent.setup()
    render(
      <Providers>
        <OfferOwnership
          api={currentApi()}
          id="art_7"
          ownerId="u_me"
          offer={OFFER}
          canOffer
          brand="Agnes"
        />
      </Providers>,
    )
    expect(screen.getByText('Waiting for Jakub Král to accept')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Offer ownership…' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Cancel offer' }))
    await waitFor(() =>
      expect(calls.map((c) => `${c.method} ${c.path}`)).toContain(
        'POST /api/artifact-ownership-transfers/tr_1/cancel',
      ),
    )
  })

  it('says what to do when cancelling fails', async () => {
    stubApi({
      'POST /api/artifact-ownership-transfers/tr_1/cancel': () =>
        json({ detail: { error: 'transfer_closed' } }, 409),
    })
    const user = userEvent.setup()
    render(
      <Providers>
        <OfferOwnership
          api={currentApi()}
          id="art_7"
          ownerId="u_me"
          offer={OFFER}
          canOffer={false}
          brand="Agnes"
        />
      </Providers>,
    )
    await user.click(screen.getByRole('button', { name: 'Cancel offer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This offer was already answered, cancelled or replaced.',
    )
  })
})
