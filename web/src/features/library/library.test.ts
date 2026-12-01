import {
  cardAttention,
  cardDescription,
  cardKind,
  cardLine,
  cardMeta,
  cardTopics,
  cardWhen,
  cardWho,
} from './columns'
import { addMenu, newFolderAction, offersUpload } from './addMenu'
import { displayName, humanize, publishedByOrganization } from './display'
import { accessLabel, inReview, ownerLine } from './sharing'
import { describe, expect, it } from 'vitest'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { libraryApi } from './api'
import { dropKind, dragOf } from './drag'
import { discardDraft, readDrafts } from './drafts'
import { buildFacets, matchesTerm } from './facets'
import { entry, row, SECTION } from './fixtures'
import { applyFacets } from '../../patterns/facets'
import {
  clearFilters,
  groupingsFor,
  inSlice,
  inView,
  isNarrowed,
  nextSearch,
  sliceOf,
  sameSearch,
  selectionOf,
  validateSearch,
  viewSearch,
  withSelection,
} from './state'
import { agentsState, alwaysUsedText } from './AgentsUseIt'
import { fieldDefs, fieldsShown, makeColumns } from './columns'
import { withMembership } from './useLibraryActions'
import type { LibraryPage, LibrarySection, ViewId } from './types'

const section = (tab: string, key: string, rows: ReturnType<typeof row>[]): LibrarySection => ({
  key,
  tab,
  label: key,
  hint: '',
  kind: '',
  glyph: '',
  band_link: null,
  count: rows.length,
  rows,
})

describe('library list state', () => {
  it('round-trips facets and display choices through the URL', () => {
    const search = validateSearch({
      q: 'x',
      owner: 'Ana\\,Bo',
      group: 'owner',
      order: 'name_asc',
      junk: 1,
    })
    expect(search).toEqual({ q: 'x', owner: 'Ana\\,Bo', group: 'owner', order: 'name_asc' })
    expect(selectionOf(search)).toEqual({ owner: ['Ana,Bo'] })
    expect(withSelection(search, { owner: ['Ana,Bo'], tag: ['a'] })).toMatchObject({
      owner: 'Ana\\,Bo',
      tag: 'a',
    })
    expect(nextSearch({ tab: 'capabilities', view: 'data' })).toEqual({ view: 'data' })
  })

  it('opens legacy links on All, keeps old kind links on their kind, with the matching filter', () => {
    expect(sliceOf({}, 'library')).toBeNull()
    expect(sliceOf({}, 'plugins')).toBeNull()
    expect(sliceOf({ view: 'skills' }, 'library')).toBeNull()
    expect(sliceOf({ view: 'data' }, 'plugins')).toBeNull()
    const files = entry('f', {}, { section: { ...SECTION, key: 'files' } })
    expect(inSlice(null, files)).toBe(true)
    expect(inSlice('memory', files)).toBe(false)
    expect(sliceOf(validateSearch({ tab: 'capabilities' }), 'library')).toBeNull()
    expect(sliceOf(validateSearch({ section: 'files' }), 'library')).toBeNull()
    expect(sliceOf(validateSearch({ sel: 'mcp_source:lin' }), 'plugins')).toBeNull()
    expect(sliceOf(validateSearch({ view: 'files' }), 'library')).toBe('files')
    expect(sliceOf(validateSearch({ tab: 'connections' }), 'plugins')).toBe('connections')
    expect(sliceOf(nextSearch({ stack: 'in_stack' }), 'library')).toBeNull()
    expect(validateSearch({ view: 'plugins' })).toEqual({ view: 'plugins' })
    expect(validateSearch({ view: 'yours' })).toEqual({})
    expect(validateSearch({ tab: 'connections' }).view).toBe('connections')
    expect(validateSearch({ tab: 'capabilities' }).view).toBeUndefined()
    expect(selectionOf({ stack: 'in_stack' })).toEqual({ avail: ['Added', 'Always on'] })
    expect(selectionOf({ scope: 'available' })).toEqual({ avail: ['Not added'] })
    expect(nextSearch({ scope: 'available', q: 'x' })).toEqual({ q: 'x', avail: 'Not added' })
    expect(validateSearch({ view: 'capabilities' })).toEqual({})
    expect(validateSearch({ view: 'agents' })).toEqual({ avail: 'Added,Always on' })
    expect(selectionOf({ avail: 'On,Required' })).toEqual({ avail: ['Added', 'Always on'] })
  })

  it('sorts rows into kind tabs by section', () => {
    const inTab = (view: ViewId, key: string) =>
      inView(view, entry('a', {}, { section: { ...entry('a').section, key } }))
    expect(inTab('data', 'recipe')).toBe(true)
    expect(inTab('data', 'data_app_table')).toBe(true)
    expect(inTab('data', 'skill')).toBe(false)
    expect(inTab('skills', 'skill')).toBe(true)
    expect(inTab('skills', 'plugin')).toBe(false)
    expect(inTab('plugins', 'plugin')).toBe(true)
    expect(inTab('connections', 'mcp_source')).toBe(true)
    expect(inTab('memory', 'memory_domain')).toBe(true)
  })
})

describe('library display names and owners', () => {
  it('searches stored files by their raw name and server match terms', () => {
    const name = '0123456789abcdef0123456789abcdef.png'
    const file = entry(
      'stored',
      { type_label: 'Image', added_iso: '2001-02-13T12:00:00', match_terms: 'Image uploaded' },
      { name },
    )
    expect(displayName(file)).toMatch(/^Image uploaded .+/)
    expect(matchesTerm(file, 'image uploaded')).toBe(true)
    expect(matchesTerm(file, name)).toBe(true)
    expect(matchesTerm(file, displayName(file))).toBe(false)
  })

  it('shows readable names for skill slugs and one wording for the organization', () => {
    expect(humanize('sql-reviewer')).toBe('SQL reviewer')
    expect(humanize('renewal-prep')).toBe('Renewal prep')
    expect(
      displayName(
        entry('c', {}, { name: 'sanity_changelog', section: { ...SECTION, key: 'mcp_source' } }),
      ),
    ).toBe('Sanity changelog')
    expect(
      displayName(
        entry('a', {}, { name: 'arr-bridge-explainer', section: { ...SECTION, key: 'skill' } }),
      ),
    ).toBe('ARR bridge explainer')
    expect(displayName(entry('b', {}, { name: 'q3-board-pack' }))).toBe('q3-board-pack')
    expect(
      displayName(
        entry(
          'c',
          { type_label: 'Image', added_iso: '' },
          { name: '8bc844fd-679b-4259-8a60-e783c216b3d4-20261022-005932-1.png' },
        ),
      ),
    ).toMatch(/^Image uploaded /)
    expect(ownerLine(entry('a', { ownership: 'shared_with_me' }), 'Your workspace')).toBe(
      'Your organization',
    )
    expect(ownerLine(entry('b', { ownership: 'shared_with_me' }), 'Olga Petrova')).toBe(
      'Olga Petrova · shared with you',
    )
  })

  it('offers only the Add items that fit the tab', () => {
    const page = (admin: boolean) =>
      ({
        add_menu: {
          upload: true,
          source: admin,
          tools: admin,
          package: admin,
          apps: admin,
          build: true,
          agent: true,
        },
      }) as unknown as LibraryPage
    const offer = (surface: 'library' | 'plugins', admin = true) =>
      addMenu(page(admin), () => {}, surface)
    const labels = (surface: 'library' | 'plugins', admin = true) => {
      const action = offer(surface, admin)
      if (!action) return []
      return 'menu' in action ? action.menu.map((item) => item.label) : [action.label]
    }
    expect(labels('library')).toEqual(['Upload files', 'Connect a data source', 'New data package'])
    const library = offer('library')
    expect(library && 'menu' in library && library.menu.map((i) => i.group)).toEqual([
      undefined,
      'Admin',
      'Admin',
    ])
    expect(labels('library', false)).toEqual(['Upload files'])
    expect(labels('plugins')).toEqual([
      'Build a skill',
      'Build a plugin',
      'Upload a skill or plugin',
      'Connect a tool',
    ])
    const tab = (view: ViewId, admin = true) => {
      const action = addMenu(page(admin), () => {}, 'plugins', view)
      return action && !('menu' in action) ? action.label : action
    }
    const skills = addMenu(page(true), () => {}, 'plugins', 'skills')
    expect(skills && 'menu' in skills && skills.menu.map((item) => item.label)).toEqual([
      'Build a skill',
      'Upload a skill or plugin',
    ])
    expect(tab('plugins')).toBe('Build a plugin')
    expect(tab('connections')).toBe('Connect a tool')
    expect(tab('connections', false)).toBeUndefined()
  })

  it('knows when the header already offers Upload files', () => {
    const page = (build: boolean) =>
      ({ add_menu: { upload: true, build } }) as unknown as LibraryPage
    expect(offersUpload(addMenu(page(true), () => {}, 'library'))).toBe(true)
    expect(offersUpload(addMenu(page(false), () => {}, 'library'))).toBe(true)
    expect(offersUpload(addMenu(page(true), () => {}, 'plugins'))).toBe(false)
  })

  it('offers New folder on Files, and on All once you hold files', () => {
    const page = { add_menu: { upload: true } } as unknown as LibraryPage
    expect(newFolderAction(page, () => {}, 'files')?.label).toBe('New folder')
    expect(newFolderAction(page, () => {}, null, true)?.label).toBe('New folder')
    expect(newFolderAction(page, () => {}, null, false)).toBeUndefined()
    expect(newFolderAction(page, () => {}, 'data', true)).toBeUndefined()
  })
})

describe('library cards', () => {
  const inSection = (key: string, overrides: Parameters<typeof entry>[1] = {}, rest = {}) =>
    entry('x', overrides, { section: { ...SECTION, key }, ...rest })

  it('gives a card one muted line and one meta line without the organization', () => {
    const now = new Date('2026-10-13')
    const org = inSection('memory_domain', {
      owner_label: 'Your organization',
      type_label: 'Memory',
      added_iso: '2026-08-25T10:00:00Z',
    })
    expect(cardLine(org)).toBe('Memory')
    expect(cardMeta(org, now)).not.toMatch(/organization/)
    expect(cardMeta(org, now)).toMatch(/25/)
    const person = inSection(
      'files',
      { owner_label: 'Olga Petrova', added_iso: null },
      {
        description: 'Board pack.',
      },
    )
    expect(cardLine(person)).toBe('Board pack.')
    expect(cardMeta(person, now)).toBe('Olga Petrova')
  })

  it('gives every card the same slots with the same meaning', () => {
    const skillRow = inSection('skill', {
      owner_label: 'Olga Petrova',
      type_label: 'Skill',
      added_iso: '2026-08-25T10:00:00Z',
      tags: ['Research'],
    })
    expect(cardKind(skillRow)).toBe('Skill')
    expect(cardWho(skillRow)).toBe('Olga Petrova')
    expect(cardWhen(skillRow, new Date('2026-10-13'))).toMatch(/25/)
    expect(cardWhen(skillRow, new Date('2026-10-13'))).not.toMatch(/2026/)
    expect(cardTopics(skillRow)).toEqual(['Research'])
    const personal = inSection(
      'mcp_source',
      { meta_text: '2 tools · Sign in needed' },
      { connection: { scope: 'per_user', state: 'sign_in_needed' } },
    )
    expect(cardKind(personal)).toBe('Connection · 2 tools')
    expect(
      cardDescription(
        inSection(
          'mcp_source',
          {},
          {
            name: 'Notion',
            description: '2 tools · You sign in yourself',
            connection: { scope: 'per_user', state: 'sign_in_needed' },
          },
        ),
      ),
    ).toBe('Your agents act as you in Notion.')
    expect(
      cardDescription(
        inSection(
          'mcp_source',
          { own_description: 'Pages your agents can read as you' },
          { description: '2 tools · You sign in yourself' },
        ),
      ),
    ).toBe('Pages your agents can read as you')
    expect(cardAttention(personal)).toBe('Sign in needed')
    expect(cardWho(inSection('memory_domain', { owner_label: 'Your workspace' }))).toBe(
      'Your organization',
    )
    expect(
      cardTopics(inSection('data_package', { meta_text: 'Finance', tags: ['finance', 'gl'] })),
    ).toEqual(['Finance', 'gl'])
  })
})

describe('library saved views', () => {
  it('keeps the view, facets, group and order, and drops the search and open details', () => {
    const search = {
      view: 'data',
      owner: 'Ana',
      group: 'owner',
      q: 'x',
      sel: 'files:a',
      v: 'v1',
    } as const
    expect(viewSearch(search)).toEqual({ view: 'data', owner: 'Ana', group: 'owner' })
    expect(sameSearch(search, { view: 'data', owner: 'Ana', group: 'owner', open: 'z' })).toBe(true)
    expect(sameSearch(search, { view: 'data', owner: 'Ana' })).toBe(false)
  })

  it('groups by kind in section order and points each group at its section anchor', () => {
    const sections = [section('knowledge', 'files', []), section('capabilities', 'skill', [])]
    const kind = groupingsFor(sections, (label) => ({ anchorId: `lib-sec-${label}` }))[0]!
    expect(kind.id).toBe('kind')
    expect(kind.order).toEqual(['files', 'skill'])
    expect(kind.head?.('skill')).toEqual({ anchorId: 'lib-sec-skill' })
    expect(
      kind.groupOf?.(entry('a', {}, { section: { ...entry('a').section, label: 'skill' } })),
    ).toBe('skill')
  })
})

describe('library facets', () => {
  it('drops a facet with a single value where every row matches', () => {
    const rows = [entry('a'), entry('b', { owner_label: 'Ana' })]
    const keys = (list: typeof rows) => buildFacets(list, []).map((f) => f.key)
    expect(keys(rows)).toContain('owner')
    expect(keys([entry('a'), entry('c')])).not.toContain('owner')
    expect(keys([entry('a', { stack_state: 'in_stack' })])).not.toContain('avail')
  })

  it('splits Agents use it into Added, Not added and Always on', () => {
    const facet = buildFacets([skill('x', { stack_state: 'in_stack' }), skill('y')], []).find(
      (f) => f.key === 'avail',
    )!
    const values = (e: ReturnType<typeof entry>) => facet.values(e)
    expect(values(skill('a', { stack_state: 'in_stack' }))).toEqual(['Added'])
    expect(values(skill('b'))).toEqual(['Not added'])
    expect(values(skill('c', { stack_state: 'in_stack', stack_locked: true }))).toEqual([
      'Always on',
    ])
    expect(values(entry('d', { stack_state: 'in_stack' }))).toEqual(['Always on'])
    expect(values(entry('e', {}, { parentKey: 'files:x', parentId: 'x' }))).toEqual([])
  })

  it('splits skills and plugins into Verified and Community by trust level, as the old tabs did', () => {
    const plugin = (id: string, overrides: Parameters<typeof entry>[1]) =>
      entry(id, overrides, { section: { ...SECTION, key: 'plugin' } })
    const curated = plugin('curated', { trust_level: 'org', marketplace_label: 'Finance' })
    const reviewed = skill('reviewed', {
      trust_level: 'verified',
      marketplace_label: 'Flea Market',
    })
    const flea = skill('flea', { trust_level: 'unverified', marketplace_label: 'Flea Market' })
    const file = entry('file')
    const rows = [curated, reviewed, flea, file]
    const facets = buildFacets(rows, [])
    const trust = facets.find((f) => f.key === 'trust')!
    expect(trust.order).toEqual(['Verified', 'Community'])
    expect(rows.map((e) => trust.values(e))).toEqual([
      ['Verified'],
      ['Verified'],
      ['Community'],
      [],
    ])
    const pick = (search: Record<string, unknown>) =>
      applyFacets(rows, facets, selectionOf(validateSearch(search))).map((e) => e.id)
    expect(pick({ trust: 'Community' })).toEqual(['flea'])
    expect(pick({ trust: 'Verified' })).toEqual(['curated', 'reviewed'])
    expect(pick({ mkt: 'Flea Market' })).toEqual(['reviewed', 'flea'])
    expect(buildFacets([flea, file], []).map((f) => f.key)).toEqual(
      expect.arrayContaining(['trust', 'marketplace']),
    )
    expect(buildFacets([file], []).map((f) => f.key)).not.toContain('trust')
  })

  it('maps the old Marketplace tab links onto the Trust filter', () => {
    expect(selectionOf(validateSearch({ tab: 'verified' }))).toEqual({ trust: ['Verified'] })
    expect(selectionOf(validateSearch({ tab: 'community' }))).toEqual({ trust: ['Community'] })
    expect(selectionOf(validateSearch({ tab: 'flea' }))).toEqual({ marketplace: ['Flea Market'] })
    expect(selectionOf(validateSearch({ tab: 'constructor' }))).toEqual({})
    expect(nextSearch(validateSearch({ tab: 'community', view: 'skills' }))).toEqual({
      view: 'skills',
      trust: 'Community',
    })
    expect(nextSearch(validateSearch({ tab: 'flea' }))).toEqual({ mkt: 'Flea Market' })
    expect(isNarrowed(validateSearch({ tab: 'verified' }))).toBe(true)
    const cleared = nextSearch(clearFilters(validateSearch({ tab: 'community' })))
    expect(selectionOf(cleared)).toEqual({})
  })
})

const skill = (id: string, overrides: Parameters<typeof entry>[1] = {}) =>
  entry(id, overrides, { section: { ...SECTION, key: 'skill' } })

describe('library agents toggle', () => {
  it('is locked for admin-required rows, absent for folder files, a switch otherwise', () => {
    expect(agentsState(skill('a'))).toEqual({ mode: 'toggle', on: false })
    expect(agentsState(skill('b', { stack_locked: true, stack_state: 'in_stack' })).mode).toBe(
      'locked',
    )
    expect(agentsState(entry('c', {}, { parentKey: 'files:x', parentId: 'x' })).mode).toBe('none')
  })

  it('says Always where agents already use everything the viewer can open', () => {
    expect(agentsState(entry('files')).mode).toBe('always')
    const granted = (key: string, locked: boolean) =>
      entry(
        'g',
        { stack_state: 'in_stack', stack_locked: locked },
        { section: { ...SECTION, key } },
      )
    expect(agentsState(granted('data_package', true)).mode).toBe('always')
    expect(agentsState(granted('memory_domain', true)).mode).toBe('always')
    expect(agentsState(granted('mcp_source', true))).toMatchObject({
      mode: 'always',
      label: '',
    })
    const personal = (state: string) =>
      entry(
        'p',
        { stack_state: 'in_stack', stack_locked: true },
        {
          section: { ...SECTION, key: 'mcp_source' },
          connection: { scope: 'per_user', state },
        },
      )
    expect(agentsState(personal('sign_in_needed'))).toMatchObject({ label: 'Sign in needed' })
    expect(agentsState(personal('connected'))).toMatchObject({
      label: '',
      reason: 'These tools run as you, in your chats and in agents you attach them to.',
    })
    const classic = entry(
      'c',
      { stack_state: 'available' },
      { section: { ...SECTION, key: 'data_package' } },
    )
    expect(agentsState(classic).mode).toBe('toggle')
  })

  it('says in the panel what agents use when there is nothing to switch', () => {
    expect(alwaysUsedText(entry('f', { visibility: 'shared' }))).toMatch(
      /everyone it is shared with/,
    )
    expect(alwaysUsedText(entry('p'))).toMatch(/It is private/)
    expect(alwaysUsedText(skill('s'))).toBeNull()
  })

  it('shows the column only where a row can be switched', () => {
    const base = {
      instanceName: 'Acme',
      view: 'files' as const,
      fields: [],
      byKind: false,
      alignExpand: false,
      expanded: new Set<string>(),
      showUnverifiedTrust: false,
      onToggleFolder: () => {},
      onToggleAgents: () => {},
      onShare: () => {},
      onMakePrivate: () => {},
      onMove: () => {},
      onCopyLink: () => {},
      onDetails: () => {},
      detailsHref: () => '',
    }
    const ids = (rows: ReturnType<typeof entry>[]) =>
      makeColumns({ ...base, rows }).map((c) => c.id)
    expect(ids([skill('a')])).toContain('agents')
    expect(ids([entry('f'), entry('g')])).not.toContain('agents')
    expect(ids([entry('f'), skill('s')])).toContain('agents')
    expect(ids([skill('b', { stack_state: 'in_stack', stack_locked: true })])).not.toContain(
      'agents',
    )
  })

  it('offers kind-specific columns and hides one that is empty everywhere', () => {
    expect(fieldsShown('files', false, null)).toEqual(['format', 'owner', 'sharing'])
    expect(fieldsShown('skills', false, null)).toEqual(['owner', 'sharing'])
    expect(fieldsShown('data', true, null)).toEqual([])
    expect(fieldsShown('all', true, null)).toEqual([])
    expect(fieldsShown('all', false, null)).toEqual(['kind'])
    expect(fieldsShown('files', false, ['owner', 'usage'])).toEqual(['owner'])
    expect(fieldDefs('connections', false).map((f) => f.key)).toEqual([
      'status',
      'owner',
      'access',
      'tags',
      'added',
    ])
  })

  it('flips the row optimistically so the switch stays usable', () => {
    const page = {
      sections: [section('knowledge', 'files', [row('a')])],
      counts: {},
    } as unknown as LibraryPage
    const next = withMembership(page, 'files:a', true)!
    expect(next.sections[0]!.rows[0]!.page.stack_state).toBe('in_stack')
    expect(next.counts.in_stack).toBe(1)
  })
})

describe('library drag and drop', () => {
  it('moves into another folder, pairs onto a loose file, refuses itself', () => {
    const dragged = dragOf(entry('a', { share_type: 'collection', file_kind: 'pdf' }))
    const folder = entry('f', { is_folder: true, file_kind: 'collection' })
    const loose = entry('b', { share_type: 'collection', file_kind: 'pdf' })
    expect(dropKind(dragged, folder)).toBe('move')
    expect(dropKind(dragged, loose)).toBe('pair')
    expect(dropKind(dragged, entry('a', { share_type: 'collection', file_kind: 'pdf' }))).toBeNull()
    expect(dropKind(dragged, entry('a', { is_folder: true }))).toBeNull()
  })
})

describe('library drafts', () => {
  it('reads builder drafts and falls back to the legacy skill slot', () => {
    localStorage.setItem('agnes_builder_draft_v1_u1', JSON.stringify({ plugin: { name: 'P' } }))
    localStorage.setItem('agnes_skill_draft_v1_u1', JSON.stringify({ name: 'S' }))
    expect(readDrafts('u1').map((d) => d.kind)).toEqual(['plugin'])
    discardDraft('u1', 'plugin')
    expect(readDrafts('u1')).toEqual([])
    localStorage.setItem('agnes_skill_draft_v1_u1', JSON.stringify({ name: 'S' }))
    expect(readDrafts('u1').map((d) => d.kind)).toEqual(['skill'])
  })
})

describe('a share waiting for an admin', () => {
  it('reads Waiting for approval and stays Private until approved', () => {
    const waiting = entry('w1', { visibility: 'private', visibility_label: 'Waiting for approval' })
    expect(inReview(waiting)).toBe(true)
    expect(cardAttention(waiting)).toBe('Waiting for approval')
    expect(accessLabel(waiting)).toBe('Private')
    expect(inReview(entry('p1', { visibility: 'private', visibility_label: 'Private' }))).toBe(
      false,
    )
  })
})

describe('organization trust mark', () => {
  it('marks what the organization published, never a connection it registered', () => {
    expect(publishedByOrganization(entry('p', { trust_level: 'org' }))).toBe(true)
    expect(publishedByOrganization(entry('b', { marketplace_builtin: true }))).toBe(true)
    expect(
      publishedByOrganization(
        entry('c', { trust_level: 'org' }, { section: { ...SECTION, key: 'mcp_source' } }),
      ),
    ).toBe(false)
  })
})

describe('library upload refusal', () => {
  const client = (status: number, error?: unknown) =>
    libraryApi({
      POST: async () => ({ error, response: new Response(null, { status }) }),
    } as unknown as ApiClient)

  it('keeps the server detail on a refusal and still reports a 422 as rejected files', async () => {
    const detail = { reason: 'collection_edit_required', hint: 'Ask for the Editor level.' }
    const refused = await client(403, { detail })
      .uploadFiles('c1', [])
      .catch((e: unknown) => e)
    expect(refused).toBeInstanceOf(ApiError)
    expect(refused).toMatchObject({ status: 403, detail })
    await expect(client(422, { detail: [] }).uploadFiles('c1', [])).resolves.toEqual({
      rejected: true,
    })
    await expect(client(200).uploadFiles('c1', [])).resolves.toEqual({ rejected: false })
  })
})
