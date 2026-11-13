import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { placeRefusal } from './placeApi'

describe('placeRefusal', () => {
  it('reads error from the unified envelope', () => {
    const error = new ApiError('refused', 400, [], { error: 'agent_unit_unknown', message: 'x' })
    expect(placeRefusal(error)).toBe('The directory no longer has that unit. Pick another one.')
  })

  it('still reads code from an older agent route answer', () => {
    const error = new ApiError('refused', 400, [], { code: 'agent_unit_unknown', message: 'x' })
    expect(placeRefusal(error)).toBe('The directory no longer has that unit. Pick another one.')
  })

  it('prefers error when both are present', () => {
    const error = new ApiError('refused', 409, [], {
      error: 'people_disabled',
      code: 'agent_unit_unknown',
    })
    expect(placeRefusal(error)).toBe('The People section is switched off on this instance.')
  })
})
