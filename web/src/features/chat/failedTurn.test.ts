import { describe, expect, it } from 'vitest'
import { answerBrokeCopy, chatErrorCopy } from './errorCopy'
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
    const notice = failedTurnNotice(
      answered('t1'),
      { outcome: 'error', turn_id: 't1' },
      again,
      'Agnes',
    )
    expect(notice).toMatchObject({ tone: 'warn', action: { label: 'Ask again', run: again } })
  })

  it('stays quiet for finished, running or older turns', () => {
    expect(
      failedTurnNotice(answered('t1'), { outcome: 'completed', turn_id: 't1' }, null, 'Agnes'),
    ).toBeNull()
    expect(
      failedTurnNotice(answered('t2'), { outcome: 'error', turn_id: 't1' }, null, 'Agnes'),
    ).toBeNull()
    expect(
      failedTurnNotice(
        { ...answered('t1'), turnInFlight: true },
        { outcome: 'error', turn_id: 't1' },
        null,
        'Agnes',
      ),
    ).toBeNull()
  })
  it('names the brand and offers no retry when the usage limit stopped the answer', () => {
    const again = () => undefined
    expect(
      failedTurnNotice(answered('t1'), { outcome: 'error', turn_id: 't1' }, again, 'Acme AI')?.text,
    ).toBe(answerBrokeCopy('Acme AI'))
    const budget = failedTurnNotice(
      answered('t1'),
      { outcome: 'budget', turn_id: 't1' },
      again,
      'Agnes',
    )
    expect(budget?.tone).toBe('warn')
    expect(budget?.action).toBeUndefined()
  })
  it('says the same thing after a reload as it did live', () => {
    const live = chatErrorCopy('Agnes', 'boom', 'engine_error')
    expect(
      failedTurnNotice(answered('t1'), { outcome: 'error', turn_id: 't1' }, null, 'Agnes')?.text,
    ).toBe(live)
  })
  it('does not blame the agent when the person declined an approval', () => {
    const declined: TranscriptState = {
      ...emptyTranscript,
      items: [
        {
          kind: 'message',
          message: {
            id: 'a1',
            role: 'assistant',
            turnId: 't1',
            parts: [
              {
                type: 'tool',
                tool_use_id: 'c1',
                tool: 'Bash',
                args: {},
                state: 'output-error',
                approval: 'deny',
              },
            ],
          },
        },
      ],
    }
    expect(
      failedTurnNotice(declined, { outcome: 'error', turn_id: 't1' }, null, 'Agnes'),
    ).toBeNull()
  })
})
