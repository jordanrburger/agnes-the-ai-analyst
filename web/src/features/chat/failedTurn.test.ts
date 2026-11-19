import { describe, expect, it } from 'vitest'
import { failedTurnNotice } from './failedTurn'
import { emptyTranscript, type TranscriptState } from './model'

const answered = (turnId: string): TranscriptState => ({
  ...emptyTranscript,
  items: [
    {
      kind: 'message',
      message: { id: 'a1', role: 'assistant', parts: [], turnId },
    },
  ],
})

describe('failed turn notice', () => {
  it('brings back the error after a reload when the last answer failed', () => {
    const again = () => undefined
    const notice = failedTurnNotice(answered('t1'), { outcome: 'error', turn_id: 't1' }, again)
    expect(notice).toMatchObject({ tone: 'error', action: { label: 'Ask again', run: again } })
  })

  it('stays quiet for finished, running or older turns', () => {
    expect(
      failedTurnNotice(answered('t1'), { outcome: 'completed', turn_id: 't1' }, null),
    ).toBeNull()
    expect(failedTurnNotice(answered('t2'), { outcome: 'error', turn_id: 't1' }, null)).toBeNull()
    expect(
      failedTurnNotice(
        { ...answered('t1'), turnInFlight: true },
        { outcome: 'error', turn_id: 't1' },
        null,
      ),
    ).toBeNull()
  })
})
