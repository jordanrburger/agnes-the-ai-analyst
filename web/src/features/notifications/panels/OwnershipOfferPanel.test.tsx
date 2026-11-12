import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { OwnershipOffer } from '../../ownership-transfer/api'
import { OwnershipOfferPanel } from './OwnershipOfferPanel'
import { Providers, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const ITEM = notification({
  kind: 'artifact_ownership_offer',
  title: 'Q3 revenue plan',
  body: null,
  url: null,
  target_type: 'artifact_ownership_transfer',
  target_id: 'tr_1',
  needs_you: true,
})

const OFFER: OwnershipOffer = {
  id: 'tr_1',
  artifact_id: 'art_7',
  artifact_title: 'Q3 revenue plan',
  from_user: { id: 'u_owner', name: 'Olga Petrova', email: 'olga@example.com' },
  to_user: { id: 'u_ada', name: 'Ada Lovelace', email: 'ada@example.com' },
  message: 'Please take over the plan',
  status: 'pending',
  close_reason: null,
  created_at: '2026-11-10T09:00:00Z',
  decided_at: null,
  target_can_open: false,
}

function mount() {
  render(
    <Providers>
      <OwnershipOfferPanel
        api={currentApi()}
        item={ITEM}
        transferId="tr_1"
        now={new Date('2026-11-10T10:00:00Z')}
      />
    </Providers>,
  )
}

describe('OwnershipOfferPanel', () => {
  it('shows the offer and reports success only after the server confirms', async () => {
    let release: (response: Response) => void = () => undefined
    stubApi({
      'GET /api/artifact-ownership-transfers/tr_1': () => json(OFFER),
      'POST /api/artifact-ownership-transfers/tr_1/accept': () =>
        new Promise<Response>((resolve) => {
          release = resolve
        }),
    })
    const user = userEvent.setup()
    mount()
    expect(await screen.findByText('Please take over the plan')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Accept' }))
    expect(await screen.findByRole('button', { name: 'Accepting…' })).toBeDisabled()
    expect(screen.queryByText('You are now the owner of this artifact.')).toBeNull()
    release(json({ ...OFFER, status: 'accepted' }))
    expect(await screen.findByText('You are now the owner of this artifact.')).toBeVisible()
  })

  it('says in plain words that the offer is closed', async () => {
    stubApi({
      'GET /api/artifact-ownership-transfers/tr_1': () => json(OFFER),
      'POST /api/artifact-ownership-transfers/tr_1/accept': () =>
        json({ detail: { error: 'transfer_closed' } }, 409),
    })
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: 'Accept' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /already answered, cancelled or replaced/,
    )
    expect(screen.queryByText('You are now the owner of this artifact.')).toBeNull()
  })
})
