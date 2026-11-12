import { describe, expect, it } from 'vitest'
import type { SettingItem } from '../../patterns/settingsParts'
import { patchFor } from './api'
import { exportText, ImportError, parseImport, planImport } from './transfer'

const item = (over: Partial<SettingItem> & Pick<SettingItem, 'key' | 'kind'>): SettingItem => ({
  area: 'look',
  group: 'Branding',
  label: over.key,
  tier: 'basic',
  value: null,
  defaultValue: null,
  source: 'default',
  effect: 'live',
  ...over,
})

const ITEMS: SettingItem[] = [
  item({ key: 'instance.name', kind: 'text', value: 'Acme', source: 'changed' }),
  item({ key: 'chat.enabled', kind: 'toggle', value: true, source: 'changed' }),
  item({ key: 'auth.providers', kind: 'list', value: ['google', 'email'], source: 'changed' }),
  item({
    key: 'ai.vertex.model_regions',
    kind: 'map',
    value: { 'claude-x': 'eu' },
    source: 'changed',
  }),
  item({
    key: 'data_source.bigquery.max_bytes',
    kind: 'number',
    value: 1073741824,
    source: 'changed',
  }),
  item({ key: 'card:sso-section/tenant_id', kind: 'text', value: 'abc', source: 'changed' }),
  item({
    key: 'instance.theme',
    kind: 'select',
    value: 'paper',
    options: [
      { value: 'paper', label: 'Paper' },
      { value: 'blue', label: 'Blue' },
    ],
  }),
  item({
    key: 'chat.spend',
    kind: 'number',
    value: 25,
    source: 'env',
    lockedReason: 'Set by the server.',
  }),
  item({ key: 'slack.token', kind: 'secret', secretSet: true, source: 'changed' }),
]

describe('export and import', () => {
  it('round-trips every exported value, including keys that contain a colon', () => {
    const text = exportText(ITEMS, 'Acme', '2026-10-07')
    expect(text).not.toContain('chat.spend')
    expect(text).not.toContain('slack')
    const parsed = parseImport(text, new Set(ITEMS.map((i) => i.key)))
    expect(parsed).toEqual({
      'instance.name': 'Acme',
      'chat.enabled': true,
      'auth.providers': ['google', 'email'],
      'ai.vertex.model_regions': { 'claude-x': 'eu' },
      'data_source.bigquery.max_bytes': 1073741824,
      'card:sso-section/tenant_id': 'abc',
    })
  })

  it('reads JSON input and refuses tab indentation and garbage', () => {
    expect(parseImport('{"instance": {"name": "X"}}', new Set(['instance.name']))).toEqual({
      'instance.name': 'X',
    })
    expect(() => parseImport('instance:\n\tname: "x"', new Set())).toThrow(ImportError)
    expect(() => parseImport('not a setting line', new Set())).toThrow(ImportError)
    expect(() => parseImport('   ', new Set())).toThrow(ImportError)
  })

  it('plans an import: applies what fits, skips the rest with a reason', () => {
    const plan = planImport(
      {
        'instance.name': 'Acme',
        'chat.enabled': 'yes',
        'instance.theme': 'blue',
        'chat.spend': 50,
        'slack.token': 'x',
        'legacy.toggle': true,
        'ai.vertex.model_regions': ['eu'],
      },
      ITEMS,
    )
    expect(plan.apply).toEqual({ 'instance.theme': 'blue' })
    expect(plan.same).toEqual(['instance.name'])
    expect(plan.wrongKind).toEqual([
      'chat.enabled (got "yes")',
      'ai.vertex.model_regions (got ["eu"])',
    ])
    expect(plan.locked).toEqual(['chat.spend'])
    expect(plan.notImportable).toEqual(['slack.token'])
    expect(plan.unknown).toEqual(['legacy.toggle'])
  })
})

describe('save request', () => {
  it('nests only the changed leaves under their sections and sends null for a reset', () => {
    const at = new Map([
      ['instance.name', { section: 'instance', path: ['name'] }],
      ['auth.keboola.project_id', { section: 'auth', path: ['keboola', 'project_id'] }],
    ])
    const patch = patchFor(
      [
        { item: ITEMS[0] as SettingItem, before: 'Acme', after: 'Foundry', reset: false },
        {
          item: item({ key: 'auth.keboola.project_id', kind: 'text' }),
          before: '12',
          after: null,
          reset: true,
        },
      ],
      (key) => at.get(key),
    )
    expect(patch).toEqual({
      instance: { name: 'Foundry' },
      auth: { keboola: { project_id: null } },
    })
  })
})

describe('clearing a field', () => {
  it('removes the override when what it falls back to is empty too', () => {
    const at = () => ({ section: 'auth', path: ['allowed_domain'] })
    const cleared = (resetValue: SettingItem['resetValue']) =>
      patchFor(
        [
          {
            item: item({ key: 'auth.allowed_domain', kind: 'list', resetValue }),
            before: ['example.com'],
            after: [],
            reset: false,
          },
        ],
        at,
      )
    expect(cleared('')).toEqual({ auth: { allowed_domain: null } })
    expect(cleared(['acme.com'])).toEqual({ auth: { allowed_domain: [] } })
  })
})

describe('server refusals', () => {
  it('reads the codes the server really sends for the two confirmations', async () => {
    const { codeOf, messageOf } = await import('./api')
    const connection = {
      error: 'connection_change_affects_registrations',
      hint: 'Tables are registered against this connection.',
    }
    const widen = {
      reason: 'enforcement_mode_would_widen',
      hint: 'Reads would use the service identity.',
    }
    expect(codeOf(connection)).toBe('connection_change_affects_registrations')
    expect(codeOf(widen)).toBe('enforcement_mode_would_widen')
    expect(messageOf(widen, 'x')).toBe('Reads would use the service identity.')
    expect(messageOf('plain text', 'x')).toBe('plain text')
  })
})

describe('map settings', () => {
  it('sends null for a key removed from a map, so it is not kept by the merge', () => {
    const patch = patchFor(
      [
        {
          item: item({ key: 'ai.vertex.model_regions', kind: 'map' }),
          before: { 'claude-a': 'eu', 'claude-b': 'us' },
          after: { 'claude-a': 'global' },
          reset: false,
        },
      ],
      () => ({ section: 'ai', path: ['vertex', 'model_regions'] }),
    )
    expect(patch).toEqual({
      ai: { vertex: { model_regions: { 'claude-a': 'global', 'claude-b': null } } },
    })
  })
})
