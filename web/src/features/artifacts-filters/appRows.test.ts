import { describe, expect, it } from 'vitest'
import type { DataAppRow } from '../data-apps-index/types'
import {
  appInPlace,
  appMatches,
  appStatus,
  appToRow,
  isUnpublished,
  kindOf,
  mergeRows,
  visibleAsAdmin,
} from './appRows'
import type { ArtifactRowData } from './types'

function app(over: Partial<DataAppRow> = {}): DataAppRow {
  return {
    id: 'app_1',
    slug: 'ceo-scorecard',
    name: 'CEO scorecard',
    effective_description: 'Revenue and retention on one screen',
    owner_user_id: 'dana',
    owner_email: 'dana@example.com',
    owner_name: 'Dana Novak',
    kind: 'hosted',
    state: 'sleeping',
    state_label: 'sleeping',
    url: 'https://ceo-scorecard.apps.example.com/',
    reachable: true,
    my_role: 'viewer',
    can_edit: false,
    managed: false,
    data_identity: 'owner',
    data_package_ids: [],
    usage_tracking: false,
    repo_mode: 'internal',
    created_at: '2026-10-10T10:00:00',
    updated_at: '2026-10-12T10:00:00',
    last_deploy_at: '2026-10-17T18:38:00',
    visibility: 'workspace',
    ...over,
  } as DataAppRow
}

const page = (id: string, updated: string, title = id): ArtifactRowData => ({
  id,
  title,
  content_kind: 'document',
  updated_at: updated,
  created_at: updated,
})

describe('appToRow', () => {
  it('turns an app into a list row that knows it is an app', () => {
    const row = appToRow(app())
    expect(kindOf(row)).toBe('App')
    expect(row.id).toBe('app:ceo-scorecard')
    expect(row.owner_name).toBe('Dana Novak')
    expect(row.updated_at).toBe('2026-10-17T18:38:00')
    expect(row.access_label).toBe('everyone')
    expect(row.capabilities).toEqual({
      share: false,
      edit: false,
      public_links: false,
      ask_agnes: false,
    })
    expect(appToRow(app({ can_edit: true, my_role: 'owner' })).capabilities?.share).toBe(true)
    expect(appToRow(app({ can_edit: true, my_role: 'admin' })).capabilities?.share).toBe(true)
    const linked = appToRow(app({ kind: 'linked', state: 'linked' }))
    expect([linked.owner_name, linked.owner_email]).toEqual(['Dana Novak', 'dana@example.com'])
  })

  it('shows a Markdown description as plain text', () => {
    const row = appToRow(
      app({ effective_description: '## Weekly **revenue** by [region](https://example.com)' }),
    )
    expect(row.head_summary).toBe('Weekly revenue by region')
  })

  const appUrl = 'https://ceo-scorecard.apps.example.com/'
  const described = 'Revenue and retention on one screen'

  it.each<[string, Partial<DataAppRow>, string | null, string]>([
    ['a published app', {}, appUrl, described],
    ['an unpublished app', { state: 'created', reachable: false }, null, 'Not published yet'],
    [
      'a running app the server says does not answer',
      { state: 'running', reachable: false },
      null,
      described,
    ],
    [
      'a stopped app the server says answers',
      { state: 'stopped', reachable: true },
      appUrl,
      described,
    ],
    [
      'a linked app without an address',
      { kind: 'linked', state: 'linked', url: '' },
      null,
      described,
    ],
  ])('opens %s only where the server says it answers', (_case, over, url, summary) => {
    const row = appToRow(app(over))
    expect(row.url).toBe(url)
    expect(row.head_summary).toBe(summary)
  })
})

describe('appStatus', () => {
  it('says only what blocks use', () => {
    expect(appStatus(app({ state: 'error' }))).toEqual({ label: 'Failed', tone: 'failed' })
    expect(appStatus(app({ state: 'stopped' }))).toEqual({ label: 'Stopped', tone: 'stopped' })
    expect(appStatus(app({ state: 'sleeping' }))).toBeNull()
    expect(appStatus(app({ state: 'created' }))).toBeNull()
    expect(isUnpublished(app({ state: 'created' }))).toBe(true)
  })
})

describe('visibleAsAdmin', () => {
  it('marks an app an admin sees only because they are an admin', () => {
    expect(visibleAsAdmin(app({ my_role: 'admin', visibility: 'private' }))).toBe(true)
    expect(visibleAsAdmin(app({ my_role: 'admin', visibility: 'shared', sent_to_me: true }))).toBe(
      false,
    )
    expect(visibleAsAdmin(app({ my_role: 'admin', visibility: 'workspace' }))).toBe(false)
    expect(visibleAsAdmin(app({ my_role: 'owner', visibility: 'private' }))).toBe(false)
    expect(visibleAsAdmin({ ...app({ my_role: 'admin' }), visible_as_admin: false })).toBe(false)
  })
})

describe('appInPlace', () => {
  it('puts an app in Mine for its owner and collaborators, and in Shared with me only when shared to you', () => {
    expect(appInPlace('mine', app(), 'dana')).toBe(true)
    expect(appInPlace('mine', app({ my_role: 'collaborator' }), 'olga')).toBe(true)
    expect(appInPlace('mine', app(), 'olga')).toBe(false)
    expect(appInPlace('shared', app({ sent_to_me: true }), 'olga')).toBe(true)
    expect(appInPlace('shared', app(), 'olga')).toBe(false)
    expect(appInPlace('watching', app(), 'dana')).toBe(false)
    expect(appInPlace('trash', app(), 'dana')).toBe(false)
  })
})

describe('appMatches', () => {
  it('matches every word of a search across the name, description and owner', () => {
    expect(appMatches(app(), 'scorecard retention')).toBe(true)
    expect(appMatches(app(), 'scorecard churn')).toBe(false)
  })

  it('ignores accents on either side', () => {
    expect(appMatches(app({ name: 'Přehled tržeb' }), 'prehled trzeb')).toBe(true)
    expect(appMatches(app({ name: 'Prehled' }), 'přehled')).toBe(true)
  })
})

describe('mergeRows', () => {
  it('keeps one newest-first stream of pages and apps', () => {
    const merged = mergeRows(
      [page('a', '2026-10-19T08:00:00+00:00'), page('b', '2026-10-10T08:00:00+00:00')],
      [appToRow(app())],
      'updated',
    )
    expect(merged.map((row) => row.id)).toEqual(['a', 'app:ceo-scorecard', 'b'])
  })

  it('lifts title matches of either kind above body matches when searching', () => {
    const pages = [
      page('nps', '2026-10-06', 'NPS verbatims'),
      page('wh', '2026-10-05', 'Warehouse cost'),
    ]
    const apps = [appToRow(app({ slug: 'cloud', name: 'Cloud cost explorer' }))]
    expect(mergeRows(pages, apps, 'relevance', 'Cost').map((row) => row.id)).toEqual([
      'wh',
      'app:cloud',
      'nps',
    ])
    expect(mergeRows(pages, apps, 'relevance').map((row) => row.id)).toEqual([
      'nps',
      'wh',
      'app:cloud',
    ])
  })

  it('leaves the server order alone when there are no apps', () => {
    const pages = [page('b', '2026-10-10T08:00:00'), page('a', '2026-10-19T08:00:00')]
    expect(mergeRows(pages, [], 'updated').map((row) => row.id)).toEqual(['b', 'a'])
  })
})
