import { describe, expect, it } from 'vitest'
import { clearsAgentRow } from './ResolveActions'

const fix = { kind: 'allow_tool' as const, label: 'Allow tool', scheduleId: 's1' }

describe('clearsAgentRow', () => {
  it('hides the row once the only asking schedule is settled', () => {
    expect(clearsAgentRow({ ...fix, runId: 'r1' }, ['s1'])).toBe(true)
    expect(clearsAgentRow({ ...fix, settles: true }, ['s1'])).toBe(true)
  })

  it('keeps the row while another schedule or run still asks', () => {
    expect(clearsAgentRow({ ...fix, runId: 'r1' }, ['s1', 's2'])).toBe(false)
    expect(clearsAgentRow(fix, ['s1'])).toBe(false)
  })
})
