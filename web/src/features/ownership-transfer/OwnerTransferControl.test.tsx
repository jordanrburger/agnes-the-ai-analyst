import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Providers, currentApi, json, stubApi } from '../notifications/panels/testSupport'
import type { OwnershipOffer } from './api'
import { OwnerTransferControl } from './OwnerTransferControl'

afterEach(() => vi.unstubAllGlobals())

const OFFER: OwnershipOffer = {
  id: 'tr_1',
  artifact_id: 'art_7',
  artifact_title: 'Q3 revenue plan',
  from_user: { id: 'u_owner', name: 'Olga Petrova', email: 'olga@example.com' },
  to_user: { id: 'u_ada', name: 'Ada Lovelace', email: 'ada@example.com' },
  message: '',
  status: 'pending',
  close_reason: null,
  created_at: '2026-11-10T09:00:00Z',
  decided_at: null,
  target_can_open: true,
}

function mount(offer: OwnershipOffer | null) {
  render(
    <Providers>
      <OwnerTransferControl
        api={currentApi()}
        artifactId="art_7"
        ownerId="u_owner"
        offer={offer}
        canOffer
      />
    </Providers>,
  )
}

describe('OwnerTransferControl', () => {
  it('sends the picked person and the message to the offer endpoint', async () => {
    const calls = stubApi({
      'GET /api/artifacts/people': () =>
        json({ data: [{ user_id: 'u_ada', email: 'ada@example.com', name: 'Ada Lovelace' }] }),
      'POST /api/artifacts/art_7/ownership-transfer': () => json(OFFER, 201),
    })
    const user = userEvent.setup()
    mount(null)
    await user.click(screen.getByRole('button', { name: 'Offer ownership…' }))
    expect(screen.getByText(/Nothing changes until the person you pick accepts/)).toBeVisible()
    await user.type(screen.getByRole('combobox', { name: 'New owner' }), 'ada')
    await user.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    await user.type(screen.getByLabelText('Message (optional)'), 'Yours now')
    await user.click(screen.getByRole('button', { name: 'Send offer' }))
    await screen.findByText(/Offer sent to Ada Lovelace/)
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.path).toBe('/api/artifacts/art_7/ownership-transfer')
    expect(post?.body).toEqual({ to_user_id: 'u_ada', message: 'Yours now' })
  })

  it('freezes the form while sending and names the person the server returns', async () => {
    let release: (response: Response) => void = () => undefined
    stubApi({
      'GET /api/artifacts/people': () =>
        json({ data: [{ user_id: 'u_ada', email: 'ada@example.com', name: 'Ada Lovelace' }] }),
      'POST /api/artifacts/art_7/ownership-transfer': () =>
        new Promise<Response>((resolve) => {
          release = resolve
        }),
    })
    const user = userEvent.setup()
    mount(null)
    await user.click(screen.getByRole('button', { name: 'Offer ownership…' }))
    await user.type(screen.getByRole('combobox', { name: 'New owner' }), 'ada')
    await user.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    await user.click(screen.getByRole('button', { name: 'Send offer' }))
    expect(screen.getByRole('combobox', { name: 'New owner' })).toBeDisabled()
    expect(screen.getByLabelText('Message (optional)')).toBeDisabled()
    release(
      json({ ...OFFER, to_user: { id: 'u_ada', name: 'Ada L.', email: 'ada@example.com' } }, 201),
    )
    await screen.findByText('Offer sent to Ada L.')
  })

  it('shows a pending offer and cancels it by transfer id', async () => {
    const calls = stubApi({
      'POST /api/artifact-ownership-transfers/tr_1/cancel': () =>
        json({ ...OFFER, status: 'cancelled' }),
    })
    const user = userEvent.setup()
    mount(OFFER)
    expect(
      screen.getByText(/Waiting for Ada Lovelace to accept\. Nothing changes until they do/),
    ).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Cancel offer' }))
    await screen.findByText('Offer cancelled')
    expect(calls.map((c) => `${c.method} ${c.path}`)).toContain(
      'POST /api/artifact-ownership-transfers/tr_1/cancel',
    )
  })
})
