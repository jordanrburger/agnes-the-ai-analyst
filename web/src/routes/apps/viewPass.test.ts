import { describe, expect, it } from 'vitest'
import { passParams, withPass } from '../../features/data-app-view/model'

describe('extra link parameters for the app page', () => {
  it('keeps short plain parameters and drops the ones Agnes reads itself', () => {
    expect(passParams({ tab: 'closing', chat: 'c1', entity: 'ACME-CZ', period: '202611' })).toEqual(
      {
        entity: 'ACME-CZ',
        period: '202611',
      },
    )
  })

  it('keeps the flag that opened the page for Agnes, not the app', () => {
    expect(passParams({ tab: 'closing', flag: 'abc123', entity: 'ACME-CZ' })).toEqual({
      entity: 'ACME-CZ',
    })
  })

  it('drops anything that is not a plain short value', () => {
    expect(
      passParams({
        entity: 'a/b',
        next: 'https://evil.example',
        Upper: 'x',
        note: { a: 1 },
        long: 'x'.repeat(200),
      }),
    ).toBeUndefined()
  })

  it('adds them to the tab path without overriding the tab’s own', () => {
    expect(withPass('/app/closing', { entity: 'E1' })).toBe('/app/closing?entity=E1')
    expect(
      withPass('/app/closing?lens=checks&entity=Own', { entity: 'E1', period: '202611' }),
    ).toBe('/app/closing?lens=checks&entity=Own&period=202611')
    expect(withPass('/app/closing', undefined)).toBe('/app/closing')
    expect(withPass('/app/closing#steps', { entity: 'E1' })).toBe('/app/closing?entity=E1#steps')
  })
})
