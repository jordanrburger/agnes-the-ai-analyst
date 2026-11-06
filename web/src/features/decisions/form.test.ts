import { describe, expect, it } from 'vitest'
import { NO_DOMAIN_CHOSEN, ORGANIZATION_WIDE, SAME_DOMAIN, pickedArea } from './form'

describe('pickedArea', () => {
  it('passes a chosen area on and ignores the placeholders', () => {
    expect(pickedArea({ domain_id: 'd-finance' })).toBe('d-finance')
    expect(pickedArea({ domain_id: NO_DOMAIN_CHOSEN })).toBeUndefined()
    expect(pickedArea({ domain_id: ORGANIZATION_WIDE })).toBeUndefined()
  })

  it('uses the replaced decision’s area when the replacement keeps it', () => {
    expect(pickedArea({ domain_id: SAME_DOMAIN }, 'd-sales')).toBe('d-sales')
    expect(pickedArea({ domain_id: SAME_DOMAIN }, null)).toBeUndefined()
  })
})
