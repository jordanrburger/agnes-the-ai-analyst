import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { item, json, renderAt, stubFetch } from '../../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/items', () => {
  it('lists active items, each linking to its page', async () => {
    renderAt('/admin/improvement/items', {
      'GET /api/memory/items': () => json({ items: [item()] }),
    })
    expect(await screen.findByRole('link', { name: 'Bench' })).toHaveAttribute(
      'href',
      '/admin/improvement/items/mitem_1',
    )
  })
})
