import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Providers, currentApi, json, stubApi } from '../../notifications/panels/testSupport'
import type { OwnershipOffer } from '../../ownership-transfer/api'
import { OfferOwnership, TransferSection } from './OtherSections'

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
          me="u_me"
          ownerId="u_me"
          ownerName="Kristina Kuzina (you)"
          offer={null}
          canOffer
          brand="Agnes"
        />
      </Providers>,
    )
    expect(screen.getByText('Kristina Kuzina (you)')).toBeVisible()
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
          me="u_me"
          ownerId="u_me"
          ownerName="Kristina Kuzina (you)"
          offer={OFFER}
          canOffer
          brand="Agnes"
        />
      </Providers>,
    )
    expect(screen.getByText('Waiting for Jakub Král to accept')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Offer ownership…' })).toBeNull()
    expect(screen.queryByText('Kristina Kuzina (you)')).toBeNull()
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
          me="u_me"
          ownerId="u_me"
          ownerName="Kristina Kuzina (you)"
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

  it('shows the person offered it Accept and Decline, never Cancel', () => {
    stubApi({})
    render(
      <Providers>
        <OfferOwnership
          api={currentApi()}
          id="art_7"
          me="u_j"
          ownerId="u_me"
          ownerName="Jakub Král (you)"
          offer={OFFER}
          canOffer={false}
          brand="Agnes"
        />
      </Providers>,
    )
    expect(
      screen.getByText('Kristina Kuzina offers you ownership of Finance handbook'),
    ).toBeVisible()
    expect(screen.getByRole('button', { name: 'Accept' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Cancel offer' })).toBeNull()
    expect(screen.queryByText(/Waiting for/)).toBeNull()
  })

  it('tells an admin outside the offer who offered it to whom, without Cancel', () => {
    stubApi({})
    render(
      <Providers>
        <OfferOwnership
          api={currentApi()}
          id="art_7"
          me="u_admin"
          ownerId="u_me"
          ownerName="Ada Admin (you)"
          offer={OFFER}
          canOffer={false}
          brand="Agnes"
        />
      </Providers>,
    )
    expect(screen.getByText('Kristina Kuzina offered ownership to Jakub Král')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Cancel offer' })).toBeNull()
  })

  it('keeps admin Transfer off while an offer waits, and says why', async () => {
    stubApi({})
    const user = userEvent.setup()
    render(
      <Providers>
        <TransferSection api={currentApi()} id="art_7" dataMode="none" waitingFor="Jakub Král" />
      </Providers>,
    )
    await user.hover(screen.getByRole('button', { name: 'Transfer' }))
    expect(
      await screen.findAllByText('Waiting for Jakub Král to accept the owner’s offer.'),
    ).not.toHaveLength(0)
  })
})
