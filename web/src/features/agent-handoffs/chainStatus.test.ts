import { describe, expect, it } from 'vitest'
import { permissionOutcome } from './chainStatus'

describe('permissionOutcome', () => {
  it('uses the card’s own verb for every answer', () => {
    expect(permissionOutcome('allowed', 'Pipeline Watch', 'Deal Desk')).toBe(
      'You allowed Pipeline Watch to hand work to Deal Desk.',
    )
    expect(permissionOutcome('denied', 'Pipeline Watch', 'Deal Desk')).toBe(
      'You didn’t allow Pipeline Watch to hand work to Deal Desk.',
    )
    expect(permissionOutcome('awaiting_permission', 'Pipeline Watch', 'Deal Desk')).toBe(
      'Allow Pipeline Watch to hand work to Deal Desk?',
    )
  })
})
