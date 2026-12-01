import { describe, expect, it } from 'vitest'
import { parts } from './AppNoticePanel'

describe('parts', () => {
  it('reads the severity and detail of an app whose name has a colon', () => {
    expect(
      parts(
        'Finance: Reconciliation · warning: Two items have no match',
        'Finance: Reconciliation',
      ),
    ).toEqual({
      app: 'Finance: Reconciliation',
      severity: 'warning',
      detail: 'Two items have no match',
    })
  })

  it('gives no detail when the sender sent none', () => {
    expect(parts('Finance: Reconciliation · info', 'Finance: Reconciliation').detail).toBe('')
  })

  it('still reads a notification from an app that was renamed since', () => {
    expect(parts('Old name · critical: Down', 'New name')).toEqual({
      app: 'Old name',
      severity: 'critical',
      detail: 'Down',
    })
  })
})
