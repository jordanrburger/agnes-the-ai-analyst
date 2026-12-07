import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Providers, currentApi, json, stubApi } from '../notifications/panels/testSupport'
import type { AppOffer } from './appApi'
import { AppOfferBanners } from './AppOfferBanner'

afterEach(() => vi.unstubAllGlobals())

const OFFER: AppOffer = {
  id: 'of_1',
  app_slug: 'board',
  app_name: 'Board',
  from_user: { id: 'u_owner', name: 'Olga Petrova', email: 'olga@example.com' },
  to_user: { id: 'u_ada', name: 'Ada Lovelace', email: 'ada@example.com' },
  message: 'Yours now',
  status: 'pending',
  close_reason: null,
  keep_as_collaborator: true,
  owner_data_access: false,
  owner_data_access_warning: null,
  created_at: '2026-12-04T09:00:00Z',
  decided_at: null,
}

const LIST = { data: [OFFER], has_more: false, next_cursor: null }

describe('AppOfferBanners', () => {
  it('accepts an offer and says the app was redeployed', async () => {
    stubApi({
      'GET /api/data-app-ownership-offers': () => json(LIST),
      'POST /api/data-app-ownership-offers/of_1/accept': () =>
        json({ ...OFFER, status: 'accepted', redeployed: true, redeploy_required: false }),
    })
    const user = userEvent.setup()
    render(
      <Providers>
        <AppOfferBanners api={currentApi()} />
      </Providers>,
    )
    expect(await screen.findByText(/Olga Petrova offers you ownership of Board/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText(/You now own Board. It was redeployed for you./)).toBeVisible()
  })

  it('asks for confirmation before taking over an app that reads as its owner', async () => {
    const accept = vi.fn(() =>
      json({ ...OFFER, status: 'accepted', redeployed: false, redeploy_required: true }),
    )
    stubApi({
      'GET /api/data-app-ownership-offers': () =>
        json({
          ...LIST,
          data: [
            { ...OFFER, owner_data_access: true, owner_data_access_warning: 'It reads your data.' },
          ],
        }),
      'POST /api/data-app-ownership-offers/of_1/accept': accept,
    })
    const user = userEvent.setup()
    render(
      <Providers>
        <AppOfferBanners api={currentApi()} />
      </Providers>,
    )
    await user.click(await screen.findByRole('button', { name: 'Accept' }))
    expect(accept).not.toHaveBeenCalled()
    expect(await screen.findByText('It reads your data.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Accept and take over' }))
    expect(await screen.findByText(/needs a redeploy/)).toBeVisible()
    expect(accept).toHaveBeenCalledTimes(1)
  })
})
