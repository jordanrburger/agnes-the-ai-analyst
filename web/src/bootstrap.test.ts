import { describe, expect, it } from 'vitest'
import { parseBootstrap, sectionTabsFor } from './bootstrap'

const BASE = {
  user: { id: '1', email: 'a@example.com', name: 'A', is_admin: true },
  csrf_token: 'tok',
  instance: { name: 'Acme Analyst' },
  route: '/admin/data-packages',
}

describe('sectionTabsFor', () => {
  it('returns the opted-in entry’s tabs for its own path', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({
        ...BASE,
        routes: [
          {
            path: '/admin/data-packages',
            spa: true,
            section_tabs: [
              { label: 'Sources', href: '/admin/data-sources', active: false, chain: true },
              { label: 'Data packages', href: '/admin/data-packages', active: true, chain: true },
            ],
          },
        ],
      }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/data-packages').map((t) => t.label)).toEqual([
      'Sources',
      'Data packages',
    ])
  })

  it('returns [] when the entry did not opt in', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({ ...BASE, routes: [{ path: '/admin/data-packages', spa: true }] }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/data-packages')).toEqual([])
  })

  it('returns [] when no entry matches the path', () => {
    const bootstrap = parseBootstrap(JSON.stringify({ ...BASE, routes: [] }))
    expect(sectionTabsFor(bootstrap, '/admin/data-packages')).toEqual([])
  })
})
