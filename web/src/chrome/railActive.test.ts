import { describe, expect, it } from 'vitest'
import type { Nav } from '../bootstrap'
import {
  activeRows,
  adminActiveHref,
  adminActiveSection,
  isAdminMode,
  railPlace,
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

  it('lights Library on a definitions page unless the named destinations own it', () => {
    expect(activeRows(nav(), railPlace('/semantic-layer/x', '')).has('library')).toBe(true)
    const named = activeRows(
      nav({ named_browse_destinations: true }),
      railPlace('/semantic-layer/x', ''),
    )
    expect(named.has('data-packages')).toBe(true)
    expect(named.has('library')).toBe(false)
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
