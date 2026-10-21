import { describe, expect, it } from 'vitest'
import {
  followLink,
  item,
  json,
  renderAt,
  stubFetch,
} from '../../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/items', () => {
  it('lists active items, each linking to its page', async () => {
    const router = renderAt('/admin/improvement/items', {
      'GET /api/memory/items': () => json({ items: [item()] }),
    })
    expect(await followLink(router, 'Bench')).toBe('/admin/improvement/items/mitem_1')
  })
})
