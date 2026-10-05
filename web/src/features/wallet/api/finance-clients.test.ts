import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../../api/client'
import { EXPOSURE, FUNDING_USERS, PEOPLE } from '../testing/fixtures'
import { handle, json, requests, stubFetch } from '../testing/harness'
import { exposureApi, exposureKeys } from './exposure'
import { fundingUsersApi } from './fundingUsers'
import { peopleApi } from './people'

stubFetch()

const api = () => createApiClient('csrf-test', 'http://localhost')

function query(path: string): URLSearchParams {
  const req = requests.find((r) => new URL(r.url).pathname === path)
  if (!req) throw new Error(`no request to ${path}`)
  return new URL(req.url).searchParams
}

describe('finance clients', () => {
  it('reads wallet exposure without an id', async () => {
    handle('GET', '/api/v1/wallet/finance/exposure', () => json(EXPOSURE))
    expect(await exposureApi(api()).get('wallet')).toEqual(EXPOSURE)
    const q = query('/api/v1/wallet/finance/exposure')
    expect(q.get('scope')).toBe('wallet')
    expect(q.has('id')).toBe(false)
  })

  it('reads a scoped exposure by id', async () => {
    handle('GET', '/api/v1/wallet/finance/exposure', () => json({ ...EXPOSURE, scope: 'user' }))
    await exposureApi(api()).get('user', 'user-ada')
    const q = query('/api/v1/wallet/finance/exposure')
    expect(q.get('scope')).toBe('user')
    expect(q.get('id')).toBe('user-ada')
    expect(exposureKeys.get('user', 'user-ada')).toEqual(['wallet', 'exposure', 'user', 'user-ada'])
  })

  it('searches people and funding users', async () => {
    handle('GET', '/api/v1/wallet/people', () => json(PEOPLE))
    handle('GET', '/api/v1/wallet/finance/funding-users', () => json(FUNDING_USERS))
    expect(await peopleApi(api()).search(' ad ')).toEqual(PEOPLE)
    expect(query('/api/v1/wallet/people').get('q')).toBe('ad')
    expect(await fundingUsersApi(api()).search('ada')).toEqual(FUNDING_USERS)
    expect(query('/api/v1/wallet/finance/funding-users').get('q')).toBe('ada')
  })

  it('does not search with fewer than two characters', async () => {
    expect(await peopleApi(api()).search(' a ')).toEqual([])
    expect(await fundingUsersApi(api()).search('')).toEqual([])
    expect(requests).toHaveLength(0)
  })
})
