import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { refusalText } from './refusals'

describe('refusalText', () => {
  it('turns the two super admin refusal codes into sentences', () => {
    expect(refusalText(new ApiError('link_needs_super_admin', 409))).toMatch(/only a super admin/)
    expect(refusalText(new ApiError('super_admin_required', 403))).toMatch(/only a super admin/i)
  })

  it('keeps any other message as it is', () => {
    expect(refusalText(new ApiError('User not found', 404))).toBe('User not found')
    expect(refusalText(new Error('network down'))).toBe('network down')
  })
})
