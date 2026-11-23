import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  EMPTY_SP_FORM,
  completeSpIdentity,
  connectSharePoint,
  hasSpIdentity,
  loadSpLevel,
  parentScopeProposals,
  pemCheck,
  scopeBody,
  treeErrorText,
  type SpConnectClient,
} from './sharepoint'
import { ConnectionSaveError } from './snowflake'
import type { SourceConnection, SpScope } from './types'

const PEM_CERT = '-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----'
const PEM_KEY = '-----BEGIN PRIVATE KEY-----\nBBB\n-----END PRIVATE KEY-----'

describe('sharepoint', () => {
  it('checks that a pasted PEM holds both blocks and is not encrypted', () => {
    expect(pemCheck(`${PEM_CERT}\n${PEM_KEY}`)?.ok).toBe(true)
    expect(pemCheck(PEM_CERT)?.ok).toBe(false)
    expect(pemCheck('-----BEGIN ENCRYPTED PRIVATE KEY-----')?.ok).toBe(false)
    expect(pemCheck('')).toBeNull()
  })

  it('creates the connection, stores the certificate, and keeps the id when the secret fails', async () => {
    const calls: string[] = []
    const client: SpConnectClient = {
      createSharePointConnection: vi.fn(async (name, config) => {
        calls.push(`post ${name} ${String(config.tenant_id)}`)
        return { id: 'sp1' } as SourceConnection
      }),
      storeSecret: vi.fn(async (_id, _value, kind) => {
        calls.push(`secret ${kind}`)
        throw new Error('vault down')
      }),
    }
    const form = {
      ...EMPTY_SP_FORM,
      tenantId: 't1',
      clientId: 'c1',
      pem: `${PEM_CERT}\n${PEM_KEY}`,
    }
    const failure = await connectSharePoint(client, form).catch((e: unknown) => e)
    expect(calls).toEqual(['post SharePoint (t1) t1', 'secret storage'])
    expect(failure).toBeInstanceOf(ConnectionSaveError)
    expect((failure as ConnectionSaveError).connectionId).toBe('sp1')
  })

  it('completes a connection that has no tenant and client ID, keeping the rest of its config', async () => {
    const empty = { id: 'sp1', config: {} } as unknown as SourceConnection
    const full = {
      id: 'sp2',
      config: { tenant_id: 't', client_id: 'c' },
    } as unknown as SourceConnection
    expect(hasSpIdentity(empty)).toBe(false)
    expect(hasSpIdentity(full)).toBe(true)
    expect(
      hasSpIdentity({ id: 'sp3', config: { tenant_id: 't' } } as unknown as SourceConnection),
    ).toBe(false)
    expect(
      hasSpIdentity({
        id: 'sp4',
        config: { tenant_id: 't', client_id: ' ' },
      } as unknown as SourceConnection),
    ).toBe(false)
    const updateConnection = vi.fn(async () => empty)
    const client = { updateConnection }
    await completeSpIdentity(
      client,
      { id: 'sp1', config: { auth_method: 'client_secret' } } as unknown as SourceConnection,
      { tenantId: ' t1 ', clientId: 'c1' },
    )
    expect(updateConnection).toHaveBeenCalledWith('sp1', {
      config: { auth_method: 'client_secret', tenant_id: 't1', client_id: 'c1' },
    })
    const failing = { updateConnection: vi.fn().mockRejectedValue(new Error('nope')) }
    await expect(
      completeSpIdentity(failing, empty, { tenantId: 't', clientId: 'c' }),
    ).rejects.toBeInstanceOf(ConnectionSaveError)
  })

  it('names the missing IDs instead of blaming the certificate', () => {
    const missing = new ApiError('x', 409, [], {
      error: 'sharepoint_cert_unresolved',
      message: 'SharePoint connection is missing required field(s): tenant_id, client_id',
    })
    expect(treeErrorText(missing)).toBe(
      'SharePoint connection is missing required field(s): tenant_id, client_id',
    )
    const noCert = new ApiError('x', 409, [], {
      error: 'sharepoint_cert_unresolved',
      message: 'SHAREPOINT_CERT_PRIVATE_KEY is not set',
    })
    expect(treeErrorText(noCert)).toMatch(/^No certificate configured yet/)
  })

  it('keeps a scope’s own settings when re-confirming it, and falls back to saved sites', async () => {
    const existing = {
      source_scope_id: 'item1',
      access_mode: 'mirrored',
      include_excluded_subtrees: true,
      drive_id: 'd1',
      min_modified: { own_value: '2026-01-01' },
    } as SpScope
    const body = scopeBody('item1', 'Site / Docs', existing, { group_ids: ['g1'] })
    expect(body).toMatchObject({
      access_mode: 'mirrored',
      include_excluded_subtrees: true,
      drive_id: 'd1',
      min_modified: '2026-01-01',
      group_ids: ['g1'],
    })

    const forbidden = new ApiError('forbidden', 403, [], {
      error: 'sharepoint_discovery_forbidden',
    })
    const sites = await loadSpLevel(
      { spTree: vi.fn().mockRejectedValue(forbidden) },
      'sp1',
      [],
      [{ id: 'site1', name: 'Finance' }],
    )
    expect(sites.map((s) => s.id)).toEqual(['site1'])
  })
})

describe('parentScopeProposals', () => {
  const site = { id: 'site', name: 'Site' }
  const drive = { id: 'drive', name: 'Docs' }
  const parent = { id: 'p', name: 'Customers' }
  const folders = ['a', 'b', 'c', 'd', 'e'].map((id) => ({
    id,
    name: id.toUpperCase(),
    selectable: true,
  }))
  const levels = new Map([['p', { trail: [site, drive, parent], folders }]])

  it('suggests the parent once three and at least half of its folders are scopes', () => {
    const [proposal] = parentScopeProposals(levels, new Set(['a', 'b', 'c']))
    expect(proposal?.parent.node.id).toBe('p')
    expect(proposal?.parent.path).toBe('Site / Docs / Customers')
    expect(proposal?.picked.map((pick) => pick.node.id)).toEqual(['a', 'b', 'c'])
    expect(proposal?.folders).toBe(5)
  })

  it('stays quiet below the threshold or when the parent is covered', () => {
    expect(parentScopeProposals(levels, new Set(['a', 'b']))).toEqual([])
    expect(parentScopeProposals(levels, new Set(['a', 'b', 'c', 'p']))).toEqual([])
    expect(parentScopeProposals(levels, new Set(['a', 'b', 'c', 'drive']))).toEqual([])
  })
})
