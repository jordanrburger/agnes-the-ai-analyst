import { expect, it } from 'vitest'
import type { Segment } from './segments'
import { updateKeys, writtenStatus } from './textingStyle'

it('treats only text written before the last steps as an update', () => {
  const segments: Segment[] = [
    { kind: 'text', key: 't0', text: "I'll take a look." },
    { kind: 'steps', key: 's1', parts: [] },
    { kind: 'text', key: 't2', text: 'Found the table.' },
    { kind: 'steps', key: 's3', parts: [] },
    { kind: 'text', key: 't4', text: 'MRR is 12.' },
  ]
  expect([...updateKeys(segments)]).toEqual(['t0', 't2'])
  expect(updateKeys(segments.slice(4)).size).toBe(0)
})

it('keeps a short one-line status and drops anything else', () => {
  expect(writtenStatus('Calculating MRR…')).toBe('Calculating MRR')
  expect(writtenStatus('a\nb')).toBe('')
  expect(writtenStatus('x'.repeat(81))).toBe('')
  expect(writtenStatus(undefined)).toBe('')
})
