import { expect, it } from 'vitest'
import type { Segment } from './segments'
import { heldKeys, liveStatus, updateKeys, writtenStatus } from './textingStyle'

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

it('keeps text written after an approval in place below it', () => {
  const segments: Segment[] = [
    { kind: 'text', key: 't0', text: "I'll take a look." },
    { kind: 'steps', key: 's1', parts: [] },
    { kind: 'decision', key: 'd2', requestId: 'r2' },
    { kind: 'text', key: 't3', text: 'Approved, writing the file now.' },
    { kind: 'steps', key: 's4', parts: [] },
    { kind: 'text', key: 't5', text: 'Done.' },
  ]
  expect([...updateKeys(segments)]).toEqual(['t0'])
})

it('holds back every part of the answer being written, not only its last part', () => {
  const segments: Segment[] = [
    { kind: 'text', key: 't0', text: "I'll take a look." },
    { kind: 'steps', key: 's1', parts: [] },
    { kind: 'text', key: 't2', text: 'No, I have no access to Slack.' },
    { kind: 'text', key: 't3', text: 'I can ask an admin for you.' },
  ]
  expect([...heldKeys(segments)]).toEqual(['t2', 't3'])
  expect(heldKeys(segments.slice(0, 2)).size).toBe(0)
})

it('keeps a short one-line status and drops anything else', () => {
  expect(writtenStatus('Calculating MRR…')).toBe('Calculating MRR')
  expect(writtenStatus('a\nb')).toBe('')
  expect(writtenStatus('x'.repeat(81))).toBe('')
  expect(writtenStatus(undefined)).toBe('')
})

it('names what the agent is doing between and during steps', () => {
  expect(liveStatus([], false)).toEqual({ label: 'Thinking…', moment: 'thinking' })
  expect(liveStatus([], true)).toEqual({ label: 'Writing…', moment: 'writing' })
  const running = {
    type: 'tool' as const,
    tool: 'query',
    tool_use_id: 't1',
    state: 'input-available' as const,
    args: { sql: 'select 1 from mrr_aggregated' },
  }
  expect(liveStatus([running], true)).toEqual({
    label: 'Looking up MRR aggregated…',
    moment: 'searching',
  })
})
