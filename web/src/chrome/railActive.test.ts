import { describe, expect, it } from 'vitest'
import type { Nav } from '../bootstrap'
import {
  activeRows,
  adminActiveHref,
  adminActiveSection,
  isAdminMode,
  railPlace,
  type RailRow,
} from './railActive'

const admin: NonNullable<Nav['admin']> = {
  home: { label: 'Overview', href: '/admin' },
  sections: [
    {
      key: 'store',
      label: 'Store',
      icon: 'package',
      href: null,
      match: [],
      tabs: [],
      items: [
        { label: 'Moderation', href: '/admin/store', match: ['/admin/store'] },
        {
          label: 'Submissions',
          href: '/admin/store/submissions',
          match: ['/admin/store/submissions'],
        },
      ],
    },
    {
      key: 'access',
      label: 'Access',
      icon: 'users',
      href: '/admin/access',
      match: ['/admin/access'],
      tabs: [],
      items: [],
    },
  ],
  docs: [],
  attention: {},
  hints: {},
}

function nav(can: Record<string, boolean> = {}, isAdmin = true): Nav {
  return {
    home: '/dashboard',
    style: 'rail',
    brand: { name: 'Agnes', short: 'Agnes', instance: '', logo: null, logo_mark: null, orb: '' },
    user: { name: 'A', email: 'a@x', picture: null, admin: isAdmin, admin_paused: false },
    can,
    bell: { needs_you: 0, needs_you_new: false, updates_unread: false, label: 'Inbox' },
    agent_attention: 0,
    logout: '/auth/logout',
    admin: isAdmin ? admin : null,
  }
}

describe('rail active state', () => {
  it('lights a Library band from the query string and leaves Library dark', () => {
    const rows = activeRows(
      nav({ rail_library_bands: true }),
      railPlace('/library', '?section=data_package'),
    )
    expect(rows.has('data-packages')).toBe(true)
    expect(rows.has('library')).toBe(false)
  })

  it('lights only the band a Library query names, and Library itself when the bands are off', () => {
    const browse: RailRow[] = ['library', 'marketplace', 'data-packages', 'memory']
    const shown = (bands: boolean, search: string) => {
      const on = activeRows(nav({ rail_library_bands: bands }), railPlace('/library', search))
      return browse.filter((row) => on.has(row))
    }
    expect(shown(true, '')).toEqual(['library'])
    expect(shown(true, '?scope=available')).toEqual(['marketplace'])
    expect(shown(true, '?section=data_package')).toEqual(['data-packages'])
    expect(shown(true, '?section=memory_domain')).toEqual(['memory'])
    for (const search of [
      '',
      '?section=data_package',
      '?section=memory_domain',
      '?scope=available',
    ])
      expect(shown(false, search)).toEqual(['library'])
  })

  it('lights Library on a definitions page unless the named destinations own it', () => {
    expect(activeRows(nav(), railPlace('/semantic-layer/x', '')).has('library')).toBe(true)
    const named = activeRows(
      nav({ named_browse_destinations: true }),
      railPlace('/semantic-layer/x', ''),
    )
    expect(named.has('data-packages')).toBe(true)
    expect(named.has('library')).toBe(false)
  })

  it.each([
    ['/knowledge', ''],
    ['/knowledge/memory', ''],
    ['/knowledge/definitions', ''],
    ['/knowledge/decisions', ''],
    ['/library', ''],
    ['/decisions', ''],
    ['/memory', ''],
    ['/semantic-layer/x', ''],
    ['/metric-catalog', ''],
    ['/certified-queries/q', ''],
  ])('lights only Knowledge on %s when the knowledge switch is on', (path, search) => {
    const variants: Array<Record<string, boolean>> = [
      {},
      { named_browse_destinations: true },
      { rail_library_bands: true },
    ]
    for (const extra of variants) {
      const rows = activeRows(nav({ knowledge_enabled: true, ...extra }), railPlace(path, search))
      expect([...rows]).toEqual(['knowledge'])
    }
  })

  it('marks Brain, not Artifacts, on /artifacts?origin=brain while brain pages are on', () => {
    const rows = activeRows(
      nav({ knowledge_enabled: true, brain_pages: true }),
      railPlace('/artifacts', '?origin=brain'),
    )
    expect([...rows]).toEqual(['knowledge'])
  })

  it('keeps Artifacts on /artifacts?origin=brain while brain pages are off', () => {
    const rows = activeRows(
      nav({ knowledge_enabled: true }),
      railPlace('/artifacts', '?origin=brain'),
    )
    expect(rows.has('artifacts')).toBe(true)
    expect(rows.has('knowledge')).toBe(false)
  })

  it('marks Artifacts, not Brain, on /artifacts and on other origins', () => {
    for (const search of ['', '?origin=person', '?keyword=brain']) {
      const rows = activeRows(
        nav({ knowledge_enabled: true, brain_pages: true }),
        railPlace('/artifacts', search),
      )
      expect(rows.has('artifacts')).toBe(true)
      expect(rows.has('knowledge')).toBe(false)
    }
  })

  it('lights Data packages for the data view and not Library when knowledge is on', () => {
    const rows = activeRows(
      nav({ knowledge_enabled: true, rail_library_bands: true }),
      railPlace('/library', '?view=data'),
    )
    expect(rows.has('data-packages')).toBe(true)
    expect(rows.has('library')).toBe(false)
    const off = activeRows(nav({ rail_library_bands: true }), railPlace('/library', '?view=data'))
    expect(off.has('data-packages')).toBe(false)
    expect(off.has('library')).toBe(true)
  })

  it('keeps Decisions, Memory and definitions on their own rows when knowledge is off', () => {
    expect(activeRows(nav(), railPlace('/decisions', '')).has('decisions')).toBe(true)
    expect(activeRows(nav(), railPlace('/knowledge', '')).has('knowledge')).toBe(false)
    expect(
      activeRows(nav({ named_browse_destinations: true }), railPlace('/memory', '')).has('memory'),
    ).toBe(true)
  })

  it('lights each named destination on its own pages and leaves Library and Artifacts dark', () => {
    const named = nav({ named_browse_destinations: true, can_agent_conversations: true })
    const lit = (path: string) => activeRows(named, railPlace(path, ''))
    expect(lit('/marketplace').has('marketplace')).toBe(true)
    expect(lit('/catalog/p/some-package').has('data-packages')).toBe(true)
    expect(lit('/memory/d/some-domain').has('memory')).toBe(true)
    expect(lit('/me/activity').has('activity')).toBe(true)
    expect(lit('/semantic-layer').has('artifacts')).toBe(false)
    for (const path of ['/marketplace', '/data-packages', '/memory'])
      expect(lit(path).has('library')).toBe(false)
  })

  it('lights New chat on an empty chat and Chats only on the page it leads to', () => {
    const lit = (path: string, search = '') => activeRows(nav(), railPlace(path, search))
    expect(lit('/chat').has('new-chat')).toBe(true)
    expect(lit('/chat', '?session=abc').has('new-chat')).toBe(false)
    expect(lit('/chats').has('chats')).toBe(true)
    expect(lit('/chat').has('chats')).toBe(false)
    expect(lit('/library').has('chats')).toBe(false)
  })

  it('lights the rows behind the topbar overflow trigger on their own pages only', () => {
    const tucked = (path: string) => {
      const on = activeRows(nav(), railPlace(path, ''))
      return on.has('chats') || on.has('agents')
    }
    expect(tucked('/chats')).toBe(true)
    expect(tucked('/agents')).toBe(true)
    expect(tucked('/agents/schedules')).toBe(true)
    expect(tucked('/library')).toBe(false)
  })

  it('enters admin mode on admin pages but not on a builder opened from the app', () => {
    expect(isAdminMode(nav(), railPlace('/admin/users', ''))).toBe(true)
    expect(isAdminMode(nav(), railPlace('/admin/mcp-sources/new', ''))).toBe(false)
    expect(isAdminMode(nav(), railPlace('/admin/mcp-sources/new', '?from=admin'))).toBe(true)
    expect(isAdminMode(nav({}, false), railPlace('/admin/users', ''))).toBe(false)
  })

  it('picks the longest matching admin entry and its section', () => {
    expect(adminActiveHref(admin, '/admin/store/submissions/7')).toBe('/admin/store/submissions')
    expect(adminActiveSection(admin, '/admin/access')).toBe('access')
    expect(adminActiveSection(admin, '/admin')).toBeNull()
  })
})
