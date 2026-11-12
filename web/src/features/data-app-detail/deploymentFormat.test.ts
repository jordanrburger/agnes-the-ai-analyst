import { describe, expect, it } from 'vitest'
import { durationWords, summarizeDeployCheck } from './deploymentFormat'

describe('deployment summary formatting', () => {
  it('turns a deploy check report into a sentence and a finding list', () => {
    expect(summarizeDeployCheck(null).sentence).toBe('Deploy check was not run')
    expect(summarizeDeployCheck({ status: 'pass', finding_count: 0, findings: [] }).sentence).toBe(
      'Deploy check passed - no findings',
    )
    const warned = summarizeDeployCheck({
      status: 'warn',
      finding_count: 2,
      findings: [
        { rule_id: 'DA001', message: 'hard-coded secret', path: 'app.py', lineno: 3 },
        { rule_id: 'DA002', message: 'open port' },
      ],
    })
    expect(warned.sentence).toBe('Deploy check found 2 problems')
    expect(warned.findings.map((f) => [f.ruleId, f.where])).toEqual([
      ['DA001', 'app.py:3'],
      ['DA002', ''],
    ])
  })

  it('words a duration', () => {
    expect(durationWords('2026-10-16T10:00:00Z', '2026-10-16T10:00:06Z')).toBe('6 s')
    expect(durationWords('2026-10-16T10:00:00Z', '2026-10-16T10:02:05Z')).toBe('2 min 5 s')
  })
})
