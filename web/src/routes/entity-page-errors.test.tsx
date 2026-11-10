import { waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch, type Handler } from '../features/improvement/testing/harness'

stubFetch()

const networkError: Handler = () => Promise.reject(new TypeError('Failed to fetch'))
const missing: Handler = () => json({ detail: 'Not found' }, 404)

interface EntityPage {
  path: string
  record: string
  extra: Record<string, Handler>
}

const pages: EntityPage[] = [
  {
    path: '/artifacts/content-systems/brief',
    record: 'GET /api/content-systems/brief/page',
    extra: {},
  },
  {
    path: '/channels/ch_1/settings',
    record: 'GET /api/v1/chat-channels/ch_1',
    extra: { 'GET /api/v1/chat-channels/ch_1/members': () => json({ data: [] }) },
  },
  {
    path: '/decisions/requests/req_1/decide',
    record: 'GET /api/decision-requests/req_1',
    extra: { 'GET /api/decisions': () => json({ items: [], has_more: false }) },
  },
]

const shownState = () =>
  Array.from(document.querySelectorAll('[data-state-kind]'), (node) =>
    node.getAttribute('data-state-kind'),
  )

describe('entity pages on a first load the route gate let through', () => {
  it.each(pages)('$path shows not found when its record is missing', async (page) => {
    renderAt(page.path, { ...page.extra, [page.record]: missing })
    await waitFor(() => expect(shownState()).toContain('not_found'))
    expect(shownState()).not.toContain('failed')
  })

  it.each(pages)('$path shows a failed state when its request fails', async (page) => {
    renderAt(page.path, { ...page.extra, [page.record]: networkError })
    await waitFor(() => expect(shownState()).toContain('failed'))
    expect(shownState()).not.toContain('not_found')
  })
})
