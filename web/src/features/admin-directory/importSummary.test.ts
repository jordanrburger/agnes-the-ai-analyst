import { describe, expect, it } from 'vitest'
import { directoryFailure, decideFailure, serverMessage } from './api'
import { ApiError } from '../../api/errors'

describe('server messages', () => {
  const refusal = (code: string, message: string) =>
    new ApiError('409', 409, [], { error: code, message })

  it('shows the message the server gives', () => {
    expect(serverMessage(refusal('x', 'the proposed manager is not an email address'))).toBe(
      'the proposed manager is not an email address',
    )
    expect(directoryFailure(refusal('x', 'the proposed manager is not an email address'))).toBe(
      'The proposed manager is not an email address.',
    )
  })

  it('does not replace the reason an Apply failed with generic advice', () => {
    expect(
      decideFailure(
        refusal('correction_not_applicable', 'the proposed manager is not an email address'),
      ),
    ).toBe('The proposed manager is not an email address.')
  })
})
