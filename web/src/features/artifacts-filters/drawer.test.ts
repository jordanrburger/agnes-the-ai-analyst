import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import type { ArtifactRowData } from '../artifacts-preview/types'
import {
  groupGrants,
  groupsUpdate,
  levelItems,
  reachCalls,
  reachHelp,
  reachItems,
  reachOf,
  rolesNote,
  readerAccessText,
  shareErrorText,
  shareUpdate,
} from './ArtifactSharing'
import { quoteOf } from './ArtifactDrawer'
import { accessHint, accessShort, publicLinksOn } from './columns'
import { isValidTag, normalizeTag, pickerTags } from './TagsField'
import { DEFAULT_DISPLAY, groupRows, parseDisplay } from './Display'
import { hasViewChanges, sameDisplay, sameSearch, viewSearch } from './Views'
import { applyFacets } from '../../patterns/facets'

function row(extra: Partial<ArtifactRowData>): ArtifactRowData {
  return {
    id: 'a1',
    title: 'Plan',
    owner_user_id: 'u-owner',
    owner_name: 'Grace Hopper',
    capabilities: { edit: false, share: false, ask_agnes: false, public_links: true },
    ...extra,
  } as ArtifactRowData
}

describe('tags', () => {
  it('normalizes the way the server does', () => {
    expect(normalizeTag('  Q4   Review ')).toBe('q4 review')
  })

  it('accepts only tags the server accepts', () => {
    expect(isValidTag('Q4 review')).toBe(true)
    expect(isValidTag('   ')).toBe(false)
    expect(isValidTag('x'.repeat(41))).toBe(false)
    expect(isValidTag('bad\u0001tag')).toBe(false)
  })

  it('lists the tags on the artifact first, then the ones you use, most used first', () => {
    expect(
      pickerTags(
        [
          { tag: 'finance', count: 4 },
          { tag: 'board', count: 2 },
          { tag: 'weekly', count: 1 },
        ],
        ['board', 'q4 review'],
      ),
    ).toEqual(['q4 review', 'finance', 'board', 'weekly'])
  })
})

describe('sharing', () => {
  it('reads who can open the link from the row', () => {
    expect(reachOf(row({ visibility: 'public', instance_audience: 'everyone' }))).toBe('public')
    expect(reachOf(row({ visibility: 'instance', instance_audience: 'everyone' }))).toBe('everyone')
    expect(reachOf(row({ visibility: 'instance', instance_audience: 'shared' }))).toBe('shared')
  })

  it('sends only groups the caller may share into, and levels other than Reader', () => {
    const grants = groupGrants({
      group_ids: ['g-own', 'g-foreign'],
      levels: { 'g-editor': 'manage' },
    })
    expect(grants).toEqual([
      { id: 'g-own', level: 'read' },
      { id: 'g-foreign', level: 'read' },
      { id: 'g-editor', level: 'manage' },
    ])
    expect(groupsUpdate(grants, new Set(['g-own', 'g-editor']))).toEqual({
      group_ids: ['g-own', 'g-editor'],
      levels: { 'g-editor': 'manage' },
    })
  })

  it('explains how a reader got access', () => {
    const names = [
      { id: 'g-eng', name: 'Engineering', is_everyone: false },
      { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
    ]
    expect(readerAccessText(row({ shared_directly: true }), 'u-me', names).access).toBe(
      'It was shared with you directly, so you can open it.',
    )
    expect(
      readerAccessText(
        row({
          via_group_ids: ['g-eng'],
          capabilities: { edit: true, share: false, ask_agnes: false, public_links: true },
        }),
        'u-me',
        names,
      ).access,
    ).toBe('You can edit it as a member of Engineering.')
    expect(readerAccessText(row({ instance_audience: 'everyone' }), 'u-me', names).access).toBe(
      'You can open it because everyone signed in here can.',
    )
    expect(readerAccessText(row({ via_group_ids: ['everyone'] }), 'u-me', names).access).toBe(
      'You can open it because everyone signed in here can.',
    )
  })

  it('turns sharing refusals into sentences', () => {
    expect(shareErrorText(new ApiError('group_not_shareable', 403))).toMatch(/groups you belong to/)
    expect(
      shareErrorText(
        new ApiError(
          JSON.stringify({
            error: 'audience_exceeded',
            message: 'live data account too narrow',
            hint: 'Remove that group.',
          }),
          409,
        ),
      ),
    ).toMatch(/^The account that fetches its live data/)
    expect(
      shareErrorText(
        new ApiError(
          JSON.stringify({ error: 'something_new', message: 'not allowed', hint: 'Try later.' }),
          409,
        ),
      ),
    ).toBe('Not allowed. Try later.')
    expect(shareErrorText(new ApiError('boom', 500))).toBe('Sharing could not be saved. Try again.')
    expect(
      shareErrorText(
        new ApiError(
          JSON.stringify({
            error: 'audience_exceeded',
            uncovered_groups: [{ group_id: 'g1', name: 'Partners' }],
            uncovered_people_count: 2,
          }),
          409,
        ),
      ),
    ).toMatch(/cannot serve Partners and 2 people shared with directly\./)
  })

  it('changes who can open the link in the same order as the settings page', () => {
    expect(reachCalls('shared', 'everyone')).toEqual([{ audience: 'everyone' }])
    expect(reachCalls('everyone', 'shared')).toEqual([{ audience: 'shared' }])
    expect(reachCalls('shared', 'public')).toEqual([{ visibility: 'public' }])
    expect(reachCalls('everyone', 'public')).toEqual([{ visibility: 'public' }])
    expect(reachCalls('public', 'shared')).toEqual([
      { audience: 'shared' },
      { visibility: 'instance' },
    ])
    expect(reachCalls('public', 'everyone')).toEqual([
      { audience: 'everyone' },
      { visibility: 'instance' },
    ])
    expect(reachCalls('public', 'public')).toEqual([])
  })

  it('builds each change on the latest saved state', () => {
    const state = {
      group_ids: ['g-own', 'g-foreign'],
      levels: { 'g-own': 'contribute' },
      users: [{ user_id: 'u1', email: 'bo@example.com', level: 'manage' }],
    }
    const own = new Set(['g-own', 'g-new'])
    expect(shareUpdate(state, { kind: 'add-person', email: 'cy@example.com' }, own)).toEqual({
      users: [
        { email: 'bo@example.com', level: 'manage' },
        { email: 'cy@example.com', level: 'read' },
      ],
    })
    expect(shareUpdate(state, { kind: 'add-person', email: 'bo@example.com' }, own)).toEqual({
      users: [{ email: 'bo@example.com', level: 'manage' }],
    })
    expect(shareUpdate(state, { kind: 'remove-person', email: 'bo@example.com' }, own)).toEqual({
      users: [],
    })
    expect(shareUpdate(state, { kind: 'add-group', id: 'g-new' }, own)).toEqual({
      group_ids: ['g-own', 'g-new'],
      levels: { 'g-own': 'contribute' },
    })
    expect(shareUpdate(state, { kind: 'group-level', id: 'g-own', level: 'read' }, own)).toEqual({
      group_ids: ['g-own'],
      levels: {},
    })
    expect(shareUpdate(state, { kind: 'remove-group', id: 'g-foreign' }, own)).toEqual({
      remove_group_ids: ['g-foreign'],
    })
    expect(() =>
      shareUpdate(
        { users: [{ user_id: 'u2', level: 'read' }] },
        { kind: 'remove-person', email: 'x@example.com' },
        own,
      ),
    ).toThrow('people_unavailable')
  })

  it('never asks for Commenters when everyone who can open it may already comment', () => {
    expect(rolesNote('shared', true)).toBeNull()
    expect(rolesNote('everyone', true)).toBe(
      'Everyone signed in can already open it and comment. Add someone here only to make them an editor.',
    )
    expect(rolesNote('public', false)).toBe(
      'Anyone with the link can already open it. Add someone here to let them comment or edit.',
    )
    expect(levelItems(true)[1]?.hint).toBe('Same as Reader while everyone can comment')
    expect(levelItems(false)[0]?.hint).toBe('Opens it')
  })

  it('takes the quoted passage of a comment from its selector', () => {
    expect(quoteOf({ id: 't1', selector: { exact: '  Q3 pipeline  ' } })).toBe('Q3 pipeline')
    expect(quoteOf({ id: 't2', selector: null })).toBeNull()
  })
})

describe('grouping', () => {
  const rows = [
    row({ id: 'a', status: 'final', my_tags: ['q3', 'board'] }),
    row({ id: 'b', status: 'draft', my_tags: [] }),
    row({ id: 'c', status: 'trashed', my_tags: ['board'] }),
  ]
  it('orders status groups draft, final, trash and leaves out empty ones', () => {
    expect(groupRows(rows, 'status', null)?.map((g) => [g.label, g.rows.length])).toEqual([
      ['Draft', 1],
      ['Final', 1],
      ['In trash', 1],
    ])
    expect(groupRows(rows, 'none', null)).toBeUndefined()
  })
  it('puts a row under each of its tags, the filtered tags first and untagged last', () => {
    expect(groupRows(rows, 'tags', null, ['q3'])?.map((g) => g.label)).toEqual([
      'q3',
      'board',
      'No tags',
    ])
  })
  it('matches all of the ticked values when a facet asks for all', () => {
    const facet = { key: 'tags', label: 'Tags', values: (r: ArtifactRowData) => r.my_tags ?? [] }
    const sel = { tags: ['board', 'q3'] }
    expect(applyFacets(rows, [facet], sel).map((r) => r.id)).toEqual(['a', 'c'])
    expect(applyFacets(rows, [{ ...facet, match: 'all' as const }], sel).map((r) => r.id)).toEqual([
      'a',
    ])
  })
})

describe('saved views', () => {
  it('keeps the view, filters and sort, never the search, selection or view id', () => {
    expect(
      viewSearch({ view: 'mine', topic: 'x', q: 'hello', sel: 'a1', v: 'v1', sort: 'title' }),
    ).toEqual({
      view: 'mine',
      topic: 'x',
      sort: 'title',
    })
    expect(sameSearch({ topic: 'x', q: 'a' }, { topic: 'x' })).toBe(true)
    expect(sameSearch({ topic: 'x' }, { topic: 'y' })).toBe(false)
  })
  it('offers to save only once something differs from the plain view', () => {
    expect(hasViewChanges({ view: 'mine' })).toBe(false)
    expect(hasViewChanges({ q: 'search only' })).toBe(false)
    expect(hasViewChanges({ state: 'Draft' })).toBe(true)
    expect(hasViewChanges({ sort: 'updated' })).toBe(false)
    expect(
      sameDisplay(
        { group: 'none', hidden: ['a' as never, 'b' as never] },
        { group: 'none', hidden: ['b' as never, 'a' as never] },
      ),
    ).toBe(true)
  })
})

describe('stored settings', () => {
  it('falls back to defaults for anything it cannot read', () => {
    expect(parseDisplay({})).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay(null)).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay({ group: 'nonsense', hidden: 'tags' })).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay({ group: 'owner', hidden: ['tags', 'bogus'] })).toEqual({
      group: 'owner',
      hidden: ['tags', 'opens'],
    })
  })
})

describe('public links turned off on the instance', () => {
  const off = { edit: true, share: true, ask_agnes: false, public_links: false }
  const publicRow = row({ visibility: 'public', access_label: 'only_owner', capabilities: off })

  it('labels a stored public row by its grants and explains why', () => {
    expect(publicLinksOn(publicRow)).toBe(false)
    expect(accessShort(publicRow)).toBe('Private')
    expect(
      accessShort(row({ visibility: 'public', access_label: 'selected', capabilities: off })),
    ).toBe('Selected')
    expect(accessHint(publicRow, 'u-me')).toContain('Public links are turned off')
  })

  it('describes the grants in the hint of a stored public row', () => {
    const ownerOnly = accessHint(publicRow, 'u-me')
    expect(ownerOnly).toContain('Public links are turned off')
    expect(ownerOnly).not.toContain('people and groups')
    const everyone = accessHint(
      row({ visibility: 'public', access_label: 'everyone', capabilities: off }),
      'u-me',
    )
    expect(everyone).toContain('Everyone signed in can open it')
    const selected = accessHint(
      row({ visibility: 'public', access_label: 'selected', capabilities: off }),
      'u-me',
    )
    expect(selected).toContain('people and groups it is shared with')
  })

  it('keeps the public label while public links are on', () => {
    const on = row({ visibility: 'public', access_label: 'public' })
    expect(publicLinksOn(on)).toBe(true)
    expect(accessShort(on)).toBe('Public link')
  })

  it('offers no public choice and explains the stored one', () => {
    expect(reachItems(false).map((item) => item.value)).toEqual(['shared', 'everyone'])
    expect(reachItems(true).map((item) => item.value)).toContain('public')
    expect(reachHelp('public', false)).toContain('turned off')
    expect(reachHelp('public', true)).toContain('without signing in')
  })

  it('does not claim everyone signed in can open a stored public artifact', () => {
    expect(rolesNote('public', true, false)).toBeNull()
    expect(readerAccessText(publicRow, 'u-me', []).access).not.toContain('everyone signed in')
  })
})
