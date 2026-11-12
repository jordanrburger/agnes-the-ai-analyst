import { describe, expect, it } from 'vitest'
import {
  connectReducer,
  hasSource,
  initialConnectState,
  isAbandonable,
  type ConnectState,
} from './connectReducer'
import type { CatalogEntry, DiscoveredTool, OAuthDiscoveryDetail } from './types'

const entry: CatalogEntry = {
  slug: 'fetch',
  name: 'Fetch',
  category: 'Web',
  description: 'Fetch web pages.',
  transport: 'http',
  endpoint: 'https://mcp.example.com/fetch',
  auth_type: 'bearer',
  docs_url: 'https://example.com/docs',
  has_icon: false,
  connected: false,
  connected_source_id: null,
  connected_enabled: null,
  verified_note: null,
}

const tool = (name: string, readOnly: boolean): DiscoveredTool => ({
  name,
  description: null,
  inputSchema: null,
  readOnly,
})

const detail: OAuthDiscoveryDetail = {
  message: 'Discovery failed.',
  authorizationEndpoint: 'https://auth.example.com/authorize',
  tokenEndpoint: 'https://auth.example.com/token',
  issuer: 'https://auth.example.com',
  redirectUri: 'https://agnes.example.com/cb',
  scopes: '',
}

const state = (patch: Partial<ConnectState> = {}): ConnectState => ({
  ...initialConnectState,
  ...patch,
})

describe('connectReducer', () => {
  it('starts on the catalog with nothing held', () => {
    expect(initialConnectState.phase).toEqual({ kind: 'browse' })
    expect(hasSource(initialConnectState)).toBe(false)
    expect(isAbandonable(initialConnectState)).toBe(false)
  })

  it('choosing a server opens its form and forgets any earlier source and name', () => {
    const next = connectReducer(
      state({
        sourceId: 's1',
        nameOverride: 'Fetch 2',
        error: 'old',
        errorLink: { label: 'x', href: '/x' },
      }),
      { type: 'choose', entry },
    )
    expect(next.phase).toEqual({ kind: 'form', entry, failure: null })
    expect(next.sourceId).toBeNull()
    expect(next.nameOverride).toBeNull()
    expect(next.error).toBeNull()
    expect(next.errorLink).toBeNull()
  })

  it('going back to the catalog clears the error but keeps the held source', () => {
    const next = connectReducer(
      state({ sourceId: 's1', error: 'old', phase: { kind: 'form', entry, failure: null } }),
      {
        type: 'back',
      },
    )
    expect(next.phase).toEqual({ kind: 'browse' })
    expect(next.error).toBeNull()
    expect(next.sourceId).toBe('s1')
  })

  it('starting work clears the error and only cancels leaving when asked', () => {
    const before = state({ leaving: true, error: 'old' })
    const keep = connectReducer(before, { type: 'start', cancelLeaving: false })
    expect(keep).toMatchObject({ busy: true, leaving: true, error: null })
    const cancel = connectReducer(before, { type: 'start', cancelLeaving: true })
    expect(cancel).toMatchObject({ busy: true, leaving: false, error: null })
  })

  it('going idle drops busy and the progress text', () => {
    const next = connectReducer(state({ busy: true, progress: 'Registering 1 of 2…' }), {
      type: 'idle',
    })
    expect(next.busy).toBe(false)
    expect(next.progress).toBeNull()
  })

  it('a failure without a link replaces an earlier link', () => {
    const next = connectReducer(state({ errorLink: { label: 'x', href: '/x' } }), {
      type: 'fail',
      message: 'Nope',
    })
    expect(next.error).toBe('Nope')
    expect(next.errorLink).toBeNull()
  })

  it('a taken name remembers the alternative for the next attempt', () => {
    const next = connectReducer(state(), {
      type: 'name-taken',
      alternative: 'Fetch 2',
      message: 'Taken',
    })
    expect(next.nameOverride).toBe('Fetch 2')
    expect(next.error).toBe('Taken')
  })

  it('a failed form keeps the failure on the phase and shows it with its link', () => {
    const link = { label: 'Open Instance settings', href: '/admin/server-config' }
    const next = connectReducer(state(), { type: 'form-failed', entry, failure: 'Broke', link })
    expect(next.phase).toEqual({ kind: 'form', entry, failure: 'Broke' })
    expect(next.error).toBe('Broke')
    expect(next.errorLink).toEqual(link)
  })

  it('curation turns on the read-only tools only', () => {
    const tools = [tool('read', true), tool('write', false), tool('list', true)]
    const next = connectReducer(state(), { type: 'curation', entry, tools })
    expect(next.phase).toEqual({ kind: 'curation', entry, tools })
    expect([...next.selectedTools]).toEqual(['read', 'list'])
  })

  it('the result clears any error', () => {
    const next = connectReducer(state({ error: 'old' }), {
      type: 'result',
      entry,
      sourceId: 's1',
      title: 'Fetch connected',
      lines: ['Done'],
      toolsRegistered: true,
      accessGranted: false,
    })
    expect(next.phase).toEqual({
      kind: 'result',
      entry,
      sourceId: 's1',
      title: 'Fetch connected',
      lines: ['Done'],
      toolsRegistered: true,
      accessGranted: false,
    })
    expect(next.error).toBeNull()
  })

  it('reset returns to the catalog with fresh selections', () => {
    const next = connectReducer(
      state({
        sourceId: 's1',
        busy: true,
        leaving: true,
        selectedTools: new Set(['a']),
        selectedGroups: new Set(['g']),
        phase: { kind: 'grant', entry, registered: 1, skipped: [] },
      }),
      { type: 'reset' },
    )
    expect(next).toEqual(initialConnectState)
    expect(next.selectedTools).not.toBe(initialConnectState.selectedTools)
  })

  it('a held source is abandonable only while its form or manual OAuth step is open', () => {
    const held = { sourceId: 's1' }
    expect(isAbandonable(state({ ...held, phase: { kind: 'form', entry, failure: null } }))).toBe(
      true,
    )
    expect(isAbandonable(state({ ...held, phase: { kind: 'oauth-manual', entry, detail } }))).toBe(
      true,
    )
    expect(
      isAbandonable(
        state({ ...held, phase: { kind: 'oauth-done', entry, signInRedirectUri: null } }),
      ),
    ).toBe(false)
    expect(isAbandonable(state({ ...held, phase: { kind: 'curation', entry, tools: [] } }))).toBe(
      false,
    )
    expect(isAbandonable(state({ phase: { kind: 'form', entry, failure: null } }))).toBe(false)
  })

  it('selections and leaving are set as given', () => {
    const tools = new Set(['a'])
    const groups = new Set(['g'])
    let next = connectReducer(state(), { type: 'select-tools', names: tools })
    next = connectReducer(next, { type: 'select-groups', ids: groups })
    next = connectReducer(next, { type: 'leaving', leaving: true })
    next = connectReducer(next, { type: 'hold', sourceId: 's9' })
    expect(next.selectedTools).toBe(tools)
    expect(next.selectedGroups).toBe(groups)
    expect(next.leaving).toBe(true)
    expect(hasSource(next)).toBe(true)
  })
})
