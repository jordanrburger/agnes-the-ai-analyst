import { describe, expect, it } from 'vitest'
import { inventoryRunStatus } from './InventoryStep'

describe('inventoryRunStatus', () => {
  it('shows no status for an import that never ran an inventory', () => {
    expect(inventoryRunStatus({ state: 'connected', error: null })).toBeNull()
    expect(inventoryRunStatus({ state: 'needs_reconnect', error: 'reconnect_required' })).toBeNull()
  })

  it('maps only inventory_failed to failed or cancelled', () => {
    expect(inventoryRunStatus({ state: 'inventory_failed', error: 'upstream_error' })?.label).toBe(
      'Failed',
    )
    expect(inventoryRunStatus({ state: 'inventory_failed', error: 'cancelled' })?.label).toBe(
      'Stopped',
    )
    expect(inventoryRunStatus({ state: 'inventory_running', error: null })?.label).toBe('Running')
  })
})
