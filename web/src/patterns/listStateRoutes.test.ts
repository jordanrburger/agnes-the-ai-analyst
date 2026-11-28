import { createMemoryHistory } from '@tanstack/react-router'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { windowTabs } from '../features/improvement/loop-columns'
import { nextSearch as nextLibrarySearch } from '../features/library/state'
import { createAppRouter } from '../router'

const BOOTSTRAP: Bootstrap = {
  user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
  csrf_token: 'tok',
  instance: { name: 'Agnes', brand: 'Agnes' },
  route: '/',
  routes: [],
}

const withTerm = (params: readonly string[], term: string) =>
  Object.fromEntries(params.map((param) => [param, term]))

const routerAt = (href: string) =>
  createAppRouter(
    BOOTSTRAP,
    createApiClient('tok', 'http://localhost'),
    createMemoryHistory({ initialEntries: [href] }),
  )

const validated = (path: string, search: Record<string, string>) =>
  routerAt('/').matchRoutes(path, search).at(-1)?.search

describe('routes keep each list search in the URL', () => {
  it.each([
    ['/admin/access/', { open: 'g-1', members_q: 'ada' }],
    ['/admin/access/resources', { resource: 'r', holders_q: 'fin' }],
    ['/agents/', { open: 'a-1', q: 'bot', topics_q: 'q3', runs_q: 'failed' }],
    ['/inbox', { item: 'n-1', people_q: 'ada' }],
    ['/admin/improvement/data-requests', { q: 'open', resolved_q: 'done' }],
    ['/admin/improvement/health', { q: 'help', proposals_q: 'claim' }],
    ['/admin/improvement/source-gaps', { q: 'gap', found_q: 'found' }],
    ['/admin/semantic-layer', { q: 'orders', unreadable_q: 'secret' }],
    ['/admin/session-analysis', { q: 'chat', changes_q: 'merged' }],
    ['/admin/store/lint', { q: 'broken' }],
    ['/admin/studio/suggestions', { q: 'rename' }],
    ['/admin/tokens', { q: 'ada@example.com' }],
    ['/admin/adoption', { window: '30d', people_q: 'ada', skills_q: 'sql' }],
    ['/admin/adoption/users/u-1', { window: '30d', skills_q: 'sql', tools_q: 'query' }],
    ['/admin/linked-apps', { source: 's-1', servers_q: 'jira' }],
    ['/catalog/p/sales', { from: 'library', q: 'orders' }],
    ['/me/activity', { skills_q: 'sql', contributors_q: 'ada' }],
    ['/home', { tool: 'cursor', agents_q: 'claude', tools_q: 'vs' }],
    ['/artifacts/', { view: 'mine', q: 'plan', copies_q: 'draft' }],
    ['/library/', { map: 'open', map_q: 'acme' }],
    ['/knowledge/map', { explore: '1', map_q: 'acme' }],
    [
      '/artifacts/a-1/',
      {
        view: 'connections',
        decisions_q: 'd',
        pages_q: 'p',
        space_items_q: 's',
        related_q: 'r',
        references_q: 'f',
        referenced_by_q: 'b',
      },
    ],
  ])('%s', (path, search) => {
    expect(validated(path, search)).toMatchObject(search)
  })

  it('reads the legacy ?user= link of the tokens page', () => {
    expect(validated('/admin/tokens', { user: 'bob@example.com' })).toMatchObject({
      user: 'bob@example.com',
    })
  })
})

describe('a panel search ends when another record opens in the panel', () => {
  it.each([
    ['/agents/?open=a-1&topics_q=x&runs_q=x&q=bot', 'open', ['topics_q', 'runs_q']],
    ['/admin/access/?open=g-1&members_q=x&q=fin', 'open', ['members_q']],
    ['/admin/access/resources?resource=r-1&holders_q=x', 'resource', ['holders_q']],
    ['/inbox?item=n-1&people_q=x', 'item', ['people_q']],
    ['/library/?map=open&map_q=x', 'map', ['map_q']],
  ] as const)('%s', (href, scope, params) => {
    const router = routerAt(href)
    const same = router.buildLocation({ to: '.', search: (prev: object) => ({ ...prev }) }).search
    for (const param of params) expect(same).toHaveProperty(param, 'x')
    const moved = router.buildLocation({
      to: '.',
      search: (prev: object) => ({ ...prev, [scope]: 'other' }),
    }).search
    for (const param of params) expect(moved).not.toHaveProperty(param)
    const written = router.buildLocation({
      to: '.',
      search: (prev: object) => ({ ...prev, [scope]: 'other', ...withTerm(params, 'new') }),
    }).search
    for (const param of params) expect(written).toHaveProperty(param, 'new')
  })
})

describe('the health window tabs carry both searches', () => {
  it('keeps q and proposals_q on every window link', () => {
    const hrefs = windowTabs('/admin/improvement/health', 30, { q: 'a', proposals_q: 'b' }).map(
      (tab) => tab.href,
    )
    for (const href of hrefs) expect(href).toMatch(/q=a.*proposals_q=b/)
  })
})

describe('the Library explorer keeps its search through the page search rebuild', () => {
  it('keeps map_q when an entity or claim opens', () => {
    expect(nextLibrarySearch({ map: 'open', map_q: 'acme', entity: 'e-1', doc: 'c-1' })).toEqual({
      map: 'open',
      map_q: 'acme',
      entity: 'e-1',
      doc: 'c-1',
    })
  })
})
