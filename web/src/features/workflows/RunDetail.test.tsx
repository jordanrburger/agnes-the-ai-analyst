import { describe, expect, it } from 'vitest'
import { stopRunBody } from './RunDetail'
import { RUN_LIVE, RUN_TEST } from './testing/fixtures'
import type { WorkflowRun } from './types'

describe('the stop dialog names the run', () => {
  it('says whether it is a test run or a live one', () => {
    expect(stopRunBody(RUN_TEST as WorkflowRun)).toMatch(/^This is a test run/)
    expect(stopRunBody(RUN_LIVE as WorkflowRun)).toMatch(/^This is a live run/)
  })
})
