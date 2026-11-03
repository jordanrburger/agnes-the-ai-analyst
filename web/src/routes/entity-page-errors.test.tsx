import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch, type Handler } from '../features/improvement/testing/harness'

stubFetch()

const networkError: Handler = () => Promise.reject(new TypeError('Failed to fetch'))
const missing: Handler = () => json({ detail: 'Not found' }, 404)

interface EntityPage {
  path: string
  record: string
  extra: Record<string, Handler>
  notFound: string
  failed: string
}

const pages: EntityPage[] = [
  {
    path: '/artifacts/content-systems/brief',
    record: 'GET /api/content-systems/brief/page',
    extra: {},
    notFound: 'Content system not found.',
    failed: 'Failed to load the content system. Reload to try again.',
  },
  {
    path: '/channels/ch_1/settings',
    record: 'GET /api/v1/chat-channels/ch_1',
    extra: { 'GET /api/v1/chat-channels/ch_1/members': () => json({ data: [] }) },
    notFound: 'This channel does not exist, or you are not a member of it.',
    failed: 'Failed to load the channel. Reload to try again.',
  },
  {
    path: '/decisions/requests/req_1/decide',
    record: 'GET /api/decision-requests/req_1',
    extra: { 'GET /api/decisions': () => json({ items: [], has_more: false }) },
    notFound: 'This request does not exist or you cannot see it.',
    failed: 'Failed to load the request. Reload to try again.',
  },
]

describe('entity pages on a first load the route gate let through', () => {
  it.each(pages)('$path shows not found when its record is missing', async (page) => {
    renderAt(page.path, { ...page.extra, [page.record]: missing })
    expect(await screen.findByText(page.notFound)).toBeInTheDocument()
    expect(screen.queryByText(page.failed)).not.toBeInTheDocument()
  })

  it.each(pages)('$path shows a failed state when its request fails', async (page) => {
    renderAt(page.path, { ...page.extra, [page.record]: networkError })
    expect(await screen.findByText(page.failed)).toBeInTheDocument()
    expect(screen.queryByText(page.notFound)).not.toBeInTheDocument()
  })
})
