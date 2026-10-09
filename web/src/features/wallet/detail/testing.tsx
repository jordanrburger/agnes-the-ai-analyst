import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'
import { WALLET_SECTIONS } from '../shell/nav'
import {
  ADA,
  ALLOWANCES,
  EXPOSURE,
  MANDATES,
  MERCHANTS,
  OVERVIEW_V2,
  PURCHASE_PAGE,
} from '../testing/fixtures'
import { handle, json, type Handler } from '../testing/harness'

export const DETAIL_ROUTES = [
  '/wallet/allowances/{user_id}',
  '/wallet/merchants/{merchant_id}',
  '/wallet/mandates/{mandate_id}',
]

export function renderDetail(path: string, overrides: Record<string, Handler> = {}) {
  handle('GET', '/api/v1/wallet/overview', () => json(OVERVIEW_V2))
  handle('GET', '/api/v1/wallet/finance/purchases', () => json(PURCHASE_PAGE))
  handle('GET', '/api/v1/wallet/merchants', () => json(MERCHANTS))
  handle('GET', '/api/v1/wallet/allowances', () => json(ALLOWANCES))
  handle('GET', '/api/v1/wallet/finance/mandates', () => json(MANDATES))
  handle('GET', '/api/v1/wallet/finance/exposure', () => json(EXPOSURE))
  handle('GET', '/api/v1/wallet/finance/people/user-ada', () => json(ADA))
  for (const [key, fn] of Object.entries(overrides)) {
    const [method = '', route = ''] = key.split(' ')
    handle(method, route, fn)
  }
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [
      ...WALLET_SECTIONS.map((s) => ({ path: s.path, spa: true })),
      ...DETAIL_ROUTES.map((p) => ({ path: p, spa: true })),
    ],
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: [path] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

export function section(id: string) {
  const el = document.getElementById(id)
  if (!el) throw new Error(`no section ${id}`)
  return within(el)
}

export async function openHeaderMenu(title: string) {
  const trigger = await screen.findByRole('button', { name: `More actions for ${title}` })
  trigger.focus()
  fireEvent.keyDown(trigger, { key: 'Enter' })
  return screen.findByRole('menu')
}

export async function chooseHeaderItem(title: string, item: string) {
  const menu = await openHeaderMenu(title)
  fireEvent.click(within(menu).getByRole('menuitem', { name: item }))
}

export function expectNoHeaderMenu(title: string) {
  expect(screen.queryByRole('button', { name: `More actions for ${title}` })).toBeNull()
}

export function expectEntityHeader(listSubtitle: RegExp) {
  expect(screen.queryByRole('button', { name: /(Un)?freeze wallet/ })).toBeNull()
  expect(document.querySelector('.page-header__subtitle')?.textContent ?? '').not.toMatch(
    listSubtitle,
  )
}
