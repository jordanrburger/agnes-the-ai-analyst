import { describe, expect, it } from 'vitest'
import { detailBackFor, parseBootstrap, sectionTabsFor } from './bootstrap'

const BASE = {
  user: { id: '1', email: 'a@example.com', name: 'A', is_admin: true },
  csrf_token: 'tok',
  instance: { name: 'Acme Analyst', brand: 'Agnes' },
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

  it('leaves out a tab whose page is switched off on this instance', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({
        ...BASE,
        route: '/admin/users',
        flags: { guards: { directory: false }, not_found: [], access: {}, requires: {} },
        routes: [
          {
            path: '/admin/users',
            spa: true,
            section_tabs: [
              { label: 'People', href: '/admin/users', active: true },
              { label: 'Directory', href: '/admin/directory', active: false },
            ],
          },
          { path: '/admin/directory', spa: true, guard: 'directory' },
        ],
      }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/users').map((t) => t.label)).toEqual(['People'])
  })

  it('returns [] when the entry did not opt in', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({ ...BASE, routes: [{ path: '/admin/data-packages', spa: true }] }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/data-packages')).toEqual([])
  })

  it('matches a concrete pathname to an opted-in parameterized entry', () => {
    const tab = { label: 'Overview', href: '/admin/data-packages/pkg_1', active: true }
    const bootstrap = parseBootstrap(
      JSON.stringify({
        ...BASE,
        routes: [
          {
            path: '/admin/data-packages/{package_id}',
            spa: true,
            literal_siblings: ['/admin/data-packages/new'],
            section_tabs: [tab],
          },
        ],
      }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/data-packages/pkg_1')).toEqual([tab])
    // A literal sibling is a different page the server answers first.
    expect(sectionTabsFor(bootstrap, '/admin/data-packages/new')).toEqual([])
  })

  it('prefers the exact literal entry over a matching template', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({
        ...BASE,
        routes: [
          {
            path: '/admin/data-packages/{package_id}',
            spa: true,
            section_tabs: [{ label: 'Detail', href: '/x', active: true }],
          },
          {
            path: '/admin/data-packages/new',
            spa: true,
            section_tabs: [{ label: 'New', href: '/y', active: true }],
          },
        ],
      }),
    )
    expect(sectionTabsFor(bootstrap, '/admin/data-packages/new').map((t) => t.label)).toEqual([
      'New',
    ])
  })

  it('returns [] when no entry matches the path', () => {
    const bootstrap = parseBootstrap(JSON.stringify({ ...BASE, routes: [] }))
    expect(sectionTabsFor(bootstrap, '/admin/data-packages')).toEqual([])
  })
})

describe('detailBackFor', () => {
  it('returns the server-resolved back link of a matching parameterized entry', () => {
    const back = { href: '/data-packages', label: 'All data packages' }
    const bootstrap = parseBootstrap(
      JSON.stringify({
        ...BASE,
        routes: [{ path: '/catalog/p/{slug}', spa: true, literal_siblings: [], detail_back: back }],
      }),
    )
    expect(detailBackFor(bootstrap, '/catalog/p/revenue-core')).toEqual(back)
  })

  it('returns undefined when the entry carries none', () => {
    const bootstrap = parseBootstrap(
      JSON.stringify({ ...BASE, routes: [{ path: '/catalog/p/{slug}', spa: true }] }),
    )
    expect(detailBackFor(bootstrap, '/catalog/p/revenue-core')).toBeUndefined()
  })
})
