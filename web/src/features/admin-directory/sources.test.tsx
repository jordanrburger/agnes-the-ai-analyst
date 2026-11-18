import { describe, expect, it } from 'vitest'
import type { DirectorySource } from './api'
import { directorySourceRows, sourceGroups } from './sources'
import type { DirectorySyncStatus } from './syncModel'

const source = (patch: Partial<DirectorySource>): DirectorySource => ({
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 4,
  matched_count: 4,
  unmatched_count: 0,
  kind: 'import',
  main: false,
  version: 1,
  stale: false,
  ...patch,
})

const syncStatus = (configured: Record<string, boolean>): DirectorySyncStatus =>
  ({
    providers: Object.entries(configured).map(([provider, on]) => ({
      provider,
      source: `sync:${provider}`,
      label: provider,
      configured: on,
      counts: { people: 1 },
      groups: { state: 'ok', summary: 'Syncing.' },
      people: { state: 'ok', summary: 'Syncing.' },
    })),
  }) as unknown as DirectorySyncStatus

describe('directorySourceRows', () => {
  it('names on the provider row the permission the banner asks for, also when only part is read', () => {
    const [row] = syncStatus({ okta: true }).providers
    const partial = {
      ...row,
      people: {
        state: 'partial',
        summary: 'Okta refused the read of every user.',
        missing_permission: 'okta.users.read',
      },
    } as DirectorySyncStatus['providers'][number]
    const okta = directorySourceRows([], { providers: [partial] }).find(
      (r) => r.key === 'sync:okta',
    )
    expect(okta?.problem).toMatchObject({ tone: 'needs-you', reason: 'Grant okta.users.read' })
  })

  it('pins the main source after admin edits, never moves it, and groups providers last by their rank', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'admin', kind: 'admin' }),
        source({ source: 'hr', rank: 2, main: true }),
        source({ source: 'lms', rank: 1 }),
        source({ source: 'sync:okta', kind: 'sync', rank: 1 }),
        source({ source: 'sync:entra', kind: 'sync', rank: 2 }),
      ],
      syncStatus({ entra: true, okta: true, google: false }),
    )
    expect(rows.map((r) => r.key)).toEqual([
      'admin',
      'hr',
      'lms',
      'sync:okta',
      'sync:entra',
      'sync:google',
    ])
    const hr = rows.find((r) => r.key === 'hr')
    expect(hr).toMatchObject({ main: true })
    expect(hr).not.toHaveProperty('movable')
    expect(rows.find((r) => r.key === 'lms')?.movable).toEqual({ up: undefined, down: undefined })
    expect(sourceGroups(rows).map((g) => [g.key, g.rows.map((r) => r.key)])).toEqual([
      ['sources', ['admin', 'hr', 'lms']],
      ['providers', ['sync:okta', 'sync:entra', 'sync:google']],
    ])
  })

  it('moves a provider by the stored ranks of every provider row, connected or not', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'sync:google', kind: 'sync', rank: 1 }),
        source({ source: 'sync:okta', kind: 'sync', rank: 2 }),
        source({ source: 'sync:entra', kind: 'sync', rank: 3 }),
      ],
      syncStatus({ okta: true, entra: true, google: false }),
    )
    const okta = rows.find((r) => r.key === 'sync:okta')
    const entra = rows.find((r) => r.key === 'sync:entra')
    expect(okta?.movable).toEqual({ up: undefined, down: { source: 'sync:okta', rank: 3 } })
    expect(entra?.movable).toEqual({ up: { source: 'sync:entra', rank: 2 }, down: undefined })
  })

  it('moves a provider that has no row yet by lifting it above its neighbour', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'sync:google', kind: 'sync', rank: 1 }),
        source({ source: 'sync:okta', kind: 'sync', rank: 2 }),
      ],
      syncStatus({ okta: true, entra: true, google: false }),
    )
    expect(rows.filter((r) => r.group === 'providers').map((r) => r.key)).toEqual([
      'sync:okta',
      'sync:entra',
      'sync:google',
    ])
    expect(rows.find((r) => r.key === 'sync:okta')?.movable?.down).toEqual({
      source: 'sync:entra',
      rank: 2,
    })
    expect(rows.find((r) => r.key === 'sync:entra')?.movable?.up).toEqual({
      source: 'sync:entra',
      rank: 2,
    })
  })

  it('lets an import be removed and remembers a rename', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'import-admin', renamed_from: 'admin' }),
        source({ kind: 'admin', source: 'admin' }),
      ],
      null,
    )
    const renamed = rows.find((row) => row.key === 'import-admin')
    expect(renamed).toMatchObject({ removable: true, people: 4, renamedFrom: 'admin' })
    expect(rows.find((row) => row.key === 'admin')?.removable).toBeUndefined()
  })

  it('orders imports by rank and carries the stale flag and the history entry', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'lms', rank: 2, stale: true }),
        source({ source: 'hr', rank: 1, imported_at: '2026-11-01T10:00:00Z' }),
      ],
      null,
    )
    const imports = rows.filter((row) => row.history)
    expect(imports.map((row) => row.key)).toEqual(['hr', 'lms'])
    expect(imports.map((row) => row.stale)).toEqual([false, true])
  })
})
