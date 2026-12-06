import { describe, expect, it } from 'vitest'
import { roleOf, mayOperate } from './useControls'
import { SHOW } from './testing/fixtures'
import type { WorkflowShow } from './types'

describe('a service workflow', () => {
  const service = { ...SHOW, instance: true, owner_user_id: null } as unknown as WorkflowShow
  it('lets an admin who may start test runs replay a run', () => {
    const admin = { ...service, instance_operations: ['test_run'] } as WorkflowShow
    expect(mayOperate(admin, roleOf(admin, 'someone'), 'test_run')).toBe(true)
    const none = { ...service, instance_operations: [] } as unknown as WorkflowShow
    expect(mayOperate(none, roleOf(none, 'someone'), 'test_run')).toBe(false)
  })
})
