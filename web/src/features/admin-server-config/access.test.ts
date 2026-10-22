import { describe, expect, it, vi } from 'vitest'
import { loadCanEdit, lockSettings, READ_ONLY_REASON } from './access'
import type { SettingsResponse } from './api'

const ok = (data: unknown) =>
  Promise.resolve({ data, response: new Response('{}', { status: 200 }) })

function apiWith(mode: string, isSuperAdmin: boolean) {
  return {
    GET: vi.fn((path: string) =>
      path === '/api/me' ? ok({ is_super_admin: isSuperAdmin }) : ok({ super_admin: mode }),
    ),
  } as never
}

describe('loadCanEdit', () => {
  it.each([
    ['off', false, true],
    ['on', false, false],
    ['on', true, true],
    ['misconfigured', false, true],
  ])('with super admin mode %s and super admin %s answers %s', async (mode, isSuper, expected) => {
    expect(await loadCanEdit(apiWith(mode, isSuper))).toBe(expected)
  })

  it('lets the page try when the answer cannot be read', async () => {
    const api = { GET: vi.fn(() => Promise.reject(new Error('offline'))) } as never
    expect(await loadCanEdit(api)).toBe(true)
  })
})

describe('lockSettings', () => {
  const data = {
    areas: [],
    cards: [],
    settings: [
      { key: 'a', locked: false, lock_reason: null },
      { key: 'b', locked: true, lock_reason: 'Set on the server (X).' },
    ],
  } as unknown as SettingsResponse

  it('locks every open setting and keeps a reason that already stands', () => {
    const [a, b] = lockSettings(data).settings
    expect(a).toMatchObject({ locked: true, lock_reason: READ_ONLY_REASON })
    expect(b).toMatchObject({ locked: true, lock_reason: 'Set on the server (X).' })
  })
})
