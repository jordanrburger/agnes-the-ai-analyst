import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  EMPTY_SP_FORM,
  checkSpCertificateOnly,
  completeSpIdentity,
  connectSharePoint,
  hasSpIdentity,
  loadSpLevel,
  parentScopeProposals,
  pemCheck,
  scopeBody,
  spCredentials,
  type SpConnectClient,
} from './sharepoint'
import { ConnectionSaveError } from './snowflake'
import type { SourceConnection, SpScope } from './types'

const PEM_CERT = '-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----'
const PEM_KEY = '-----BEGIN PRIVATE KEY-----\nBBB\n-----END PRIVATE KEY-----'

describe('sharepoint', () => {
  it('offers the server certificate only when the server has one', () => {
    expect(spCredentials(false).some((c) => c.value === 'env')).toBe(false)
    expect(spCredentials(true).some((c) => c.value === 'env')).toBe(true)
  })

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
      spGenerateCertificate: vi.fn(),
    }
    const form = {
      ...EMPTY_SP_FORM,
      credential: 'upload' as const,
      tenantId: 't1',
      clientId: 'c1',
      pem: `${PEM_CERT}\n${PEM_KEY}`,
    }
    const failure = await connectSharePoint(client, form).catch((e: unknown) => e)
    expect(calls).toEqual(['post SharePoint (t1) t1', 'secret storage'])
    expect(failure).toBeInstanceOf(ConnectionSaveError)
    expect((failure as ConnectionSaveError).connectionId).toBe('sp1')
  })

  it('generates the certificate on the server instead of storing a pasted secret', async () => {
    const certificate = {
      certificate_pem: PEM_CERT,
      filename: 'sp1.cer',
      thumbprint_sha1_hex: 'AB',
      thumbprint_x5t: 'qw',
      subject: 'CN=x',
      not_after: null,
      replaced: false,
    }
    const client: SpConnectClient = {
      createSharePointConnection: vi.fn(async () => ({ id: 'sp1' }) as SourceConnection),
      storeSecret: vi.fn(),
      spGenerateCertificate: vi.fn(async () => certificate),
    }
    const saved = await connectSharePoint(client, { ...EMPTY_SP_FORM, name: 'Corp' })
    expect(saved).toEqual({ id: 'sp1', certificate })
    expect(client.spGenerateCertificate).toHaveBeenCalledWith('sp1', false)
    expect(client.storeSecret).not.toHaveBeenCalled()
    expect(checkSpCertificateOnly(EMPTY_SP_FORM)).not.toBeNull()
  })

  it('completes a connection that has no tenant and client ID from its current row', async () => {
    const row = (config: Record<string, unknown>) =>
      ({ id: 'sp1', config }) as unknown as SourceConnection
    const form = { tenantId: ' t1 ', clientId: 'c1' }
    expect(hasSpIdentity(row({}))).toBe(false)
    expect(hasSpIdentity(row({ tenant_id: 't' }))).toBe(false)
    expect(hasSpIdentity(row({ tenant_id: 't', client_id: ' ' }))).toBe(false)
    expect(hasSpIdentity(row({ tenant_id: 't', client_id: 'c' }))).toBe(true)

    const updateConnection = vi.fn(async () => row({}))
    const connections = vi.fn(async () => [
      row({ auth_method: 'client_secret', extraction: { x: 1 } }),
    ])
    await completeSpIdentity({ connections, updateConnection }, 'sp1', form)
    expect(updateConnection).toHaveBeenCalledWith('sp1', {
      config: {
        auth_method: 'client_secret',
        extraction: { x: 1 },
        tenant_id: 't1',
        client_id: 'c1',
      },
    })

    updateConnection.mockClear()
    connections.mockResolvedValue([row({ tenant_id: 't1', client_id: 'c1' })])
    await completeSpIdentity({ connections, updateConnection }, 'sp1', form)
    connections.mockResolvedValue([row({ tenant_id: 'a', client_id: 'b' })])
    await expect(
      completeSpIdentity({ connections, updateConnection }, 'sp1', form),
    ).rejects.toBeInstanceOf(ConnectionSaveError)
    expect(updateConnection).not.toHaveBeenCalled()

    connections.mockResolvedValue([])
    await expect(
      completeSpIdentity({ connections, updateConnection }, 'sp1', form),
    ).rejects.toBeInstanceOf(ConnectionSaveError)
  })

  it('stores the CPU profile when explicitly saving a scope with a legacy GPU profile', () => {
    const legacy = {
      source_scope_id: 'item1',
      preparation_profile: 'docling-cuda',
      anonymize: false,
      anonymization_declared: false,
      group_ids: [],
      include_excluded_subtrees: false,
      no_group_warning: false,
      tiered: false,
    } satisfies SpScope
    const standard = { ...legacy, preparation_profile: 'default' } satisfies SpScope

    expect(scopeBody('item1', 'Site / Docs', legacy, { anonymize: true })).toMatchObject({
      anonymize: true,
      preparation_profile: 'docling-cpu',
    })
    expect(
      scopeBody('item1', 'Site / Docs', legacy, { preparation_profile: 'default' }),
    ).toHaveProperty('preparation_profile', 'default')
    expect(scopeBody('item1', 'Site / Docs', standard, { anonymize: true })).not.toHaveProperty(
      'preparation_profile',
    )
    expect(legacy.preparation_profile).toBe('docling-cuda')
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
