import { describe, expect, it } from 'vitest'
import {
  dataGapText,
  groupConnections,
  holdsPlugin,
  knowledgeCount,
  mergeMarketplace,
  parseToolsHealth,
  pluginLabel,
  pluginToggled,
  purchasedConnections,
  scopeIds,
  surfaceSummary,
  toolsHealthLine,
  unknownConnection,
  unknownKnowledge,
  unknownPlugin,
  withSignInMode,
  type MarketplaceItem,
  type MyConnection,
  type PassthroughTool,
  type WalletAccess,
} from './ingredients'

const tool = (source: string, name: string, mutating = false): PassthroughTool => ({
  source_id: source,
  source_name: source.toUpperCase(),
  exposed_name: name,
  mutating,
  sign_in: 'personal',
  tool_id: `${source}.${name}`,
})

const item = (id: string, name: string, installed = false): MarketplaceItem => ({
  id,
  name,
  installed,
  type: 'plugin',
  source: 'curated',
  detail_url: '',
  distinct_users_30d: 0,
  distinct_users_7d: 0,
  invocations_30d: 0,
  invocations_7d: 0,
  is_required: false,
  is_viewer_owner: false,
  publisher_kind: 'organization',
  stack_count: 0,
  verification_state: 'verified',
})

const access = (over: Partial<WalletAccess>): WalletAccess => ({
  access_id: 'a',
  adapter: 'apify',
  balance_observed_at: null,
  balance_status: 'ok',
  balance_usd: null,
  buying_agent_id: 'x',
  expires_at: '2026-12-01T00:00:00Z',
  funding_user_id: 'u',
  is_manager: true,
  manager_user_id: 'u',
  mcp_source_id: 'paid',
  mutating_tools: ['run'],
  purchase_id: null,
  purchase_state: null,
  sharing: { everyone: false, group_ids: [], locked: false },
  status: 'active',
  tools: ['run', 'read'],
  ...over,
})

const myConnection = (over: Partial<MyConnection>): MyConnection[] => [
  {
    id: 's',
    name: 'Jira',
    auth_kind: 'oauth',
    has_secret: false,
    stored: false,
    can_act: true,
    cannot_do: '',
    category: '',
    connect_hint: '',
    display_name: 'Jira',
    example_question: '',
    has_icon: false,
    has_tools: true,
    offered: true,
    popular: false,
    source_has_tools: true,
    summary: '',
    ...over,
  },
]

describe('connection pool', () => {
  it('groups tools by source, adds active purchased access and sorts by name', () => {
    const purchased = purchasedConnections([
      access({}),
      access({ status: 'expired', mcp_source_id: 'old' }),
    ])
    const pool = groupConnections(
      [tool('zeta', 'a'), tool('alpha', 'b', true), tool('zeta', 'c')],
      purchased,
    )
    expect(pool.map((c) => c.id)).toEqual(['alpha', 'paid', 'zeta'])
    expect(pool[2]?.tools.map((t) => t.name)).toEqual(['a', 'c'])
    expect(pool[1]).toMatchObject({
      name: 'Purchased access: apify (expires 2026-12-01)',
      purchased: true,
      tools: [
        { name: 'run', mutating: true },
        { name: 'read', mutating: false },
      ],
    })
  })
})

describe('marketplace pool', () => {
  it('fails only when both tabs fail, de-dupes and puts installed items first', () => {
    expect(mergeMarketplace(null, null)).toBeNull()
    const merged = mergeMarketplace(
      [item('b', 'Beta'), item('a', 'Alpha')],
      [item('b', 'Beta'), item('c', 'Gamma', true)],
    )
    expect(merged?.map((p) => p.id)).toEqual(['c', 'a', 'b'])
  })

  it('treats the listing id and the stored id of one item as the same plugin', () => {
    const skill: MarketplaceItem = { ...item('flea-abc', 'Churn review'), source: 'flea' }
    const plugin = item('curated-mkt/reports', 'Reports')
    const taken = scopeIds([skill, plugin])
    expect(holdsPlugin(['abc', 'mkt/reports'], skill, taken)).toBe(true)
    expect(holdsPlugin(['abc', 'mkt/reports'], plugin, taken)).toBe(true)
    expect(holdsPlugin(['other'], plugin, taken)).toBe(false)
    expect(pluginToggled(['abc', 'flea-abc', 'mkt/reports'], skill, taken)).toEqual(['mkt/reports'])
    expect(pluginToggled(['mkt/reports'], skill, taken)).toEqual(['mkt/reports', 'flea-abc'])
  })

  it('keeps a plugin whose scope id is another plugin’s listing id', () => {
    const team = item('curated-team/reports', 'Reports')
    const curatedTeam = item('curated-curated-team/reports', 'Reports')
    const taken = scopeIds([team, curatedTeam])
    const both = ['team/reports', 'curated-team/reports']
    expect(pluginToggled(both, team, taken)).toEqual(['curated-team/reports'])
    expect(pluginToggled(both, curatedTeam, taken)).toEqual(['team/reports'])
    expect(holdsPlugin(['curated-team/reports'], team, taken)).toBe(false)
    expect(pluginToggled([], team, taken)).toEqual(['team/reports'])
  })

  it('humanises an unknown plugin id', () => {
    expect(pluginLabel('mkt/curated-sales_report')).toBe('Sales report')
    expect(pluginLabel('')).toBe('A plugin')
    expect(unknownPlugin('x', false, true).state).toBe('Not checked')
  })
})

describe('unknown attachments', () => {
  it('tells apart someone else’s, unshared and deleted knowledge', () => {
    expect(unknownKnowledge('k', { owned: false, attachedNames: {} }).state).toBe(
      'Not available to you',
    )
    expect(unknownKnowledge('k', { owned: true, attachedNames: { k: 'Sales' } })).toMatchObject({
      name: 'Sales',
      state: 'Not shared with you',
    })
    expect(unknownKnowledge('k', { owned: true, attachedNames: {} }).state).toBe('Deleted')
  })

  it('counts deleted knowledge out for the owner only', () => {
    const pool = [{ id: 'a', kind: 'data' as const, name: 'A', description: '', meta: '' }]
    expect(
      knowledgeCount(['a', 'b', 'gone'], { owned: true, pool, attachedNames: { b: 'B' } }),
    ).toBe(2)
    expect(knowledgeCount(['a', 'gone'], { owned: false, pool, attachedNames: {} })).toBe(2)
  })

  it('offers sign-in or reconnect for a connection the caller has not signed in to', () => {
    expect(unknownConnection('s', null).state).toBe('Loading')
    expect(unknownConnection('s', 'failed').state).toBe('Not checked')
    expect(unknownConnection('x', []).state).toBe('Not available')
    expect(unknownConnection('s', myConnection({}))).toMatchObject({
      state: 'Sign in needed',
      action: { label: 'Sign in', href: '/api/mcp/sources/s/oauth/authorize' },
    })
    expect(
      unknownConnection('s', myConnection({ stored: true, auth_kind: 'secret' })),
    ).toMatchObject({
      state: 'Sign-in expired',
      action: { label: 'Reconnect', href: '/settings/connections' },
    })
    expect(unknownConnection('s', myConnection({ has_secret: true })).state).toBe(
      'No tools for you',
    )
  })
})

describe('sign-in modes', () => {
  it('stores the default by dropping the key', () => {
    expect(withSignInMode({ s: 'owner', t: 'owner' }, 's', 'each_person')).toEqual({ t: 'owner' })
    expect(withSignInMode({}, 's', 'owner_only')).toEqual({ s: 'owner_only' })
  })
})

describe('words', () => {
  it('summarises withheld tools', () => {
    expect(toolsHealthLine(parseToolsHealth({ tools_check: 'failed' }))).toMatch(/Couldn’t check/)
    expect(
      toolsHealthLine(
        parseToolsHealth({
          tools_unavailable: [{ name: 'a' }, { name: 'b' }],
          tools_limited: [{}],
          tools_hidden_unavailable: 3,
        }),
      ),
    ).toBe("2 tools aren't available to you; 1 tool is limited; 3 more unavailable")
    expect(toolsHealthLine(parseToolsHealth({}))).toBeNull()
  })

  it('names missing and locked template data', () => {
    const text = dataGapText([
      { name: 'crm', state: 'missing' },
      { name: 'billing', state: 'missing' },
      { name: 'hr', state: 'no_access' },
    ])
    expect(text).toContain('Crm and Billing')
    expect(text).toContain('Hr')
    expect(dataGapText([])).toBe('')
  })

  it('counts planned surfaces beside web chat', () => {
    expect(surfaceSummary({ web: true })).toBe('Web chat')
    expect(surfaceSummary({ web: true, slack: true, mcp: true })).toBe('Web chat · 2 planned')
  })
})
