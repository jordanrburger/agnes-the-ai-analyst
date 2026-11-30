import { describe, expect, it } from 'vitest'
import { replyAfter } from './answerHandoff'
import type { TranscriptItem } from './model'

const message = (role: 'user' | 'assistant', text: string): TranscriptItem =>
  ({
    kind: 'message',
    message: { id: text, role, parts: [{ type: 'text', text }] },
  }) as TranscriptItem

const view = '```agnes-view\n{"blocks":[{"type":"note","text":"Hi"}]}\n```'

describe('replyAfter', () => {
  it('collects replies until the next answer that brings its own view', () => {
    const items = [
      message('assistant', `Pick one.\n\n${view}`),
      message('user', 'Use Data app.'),
      message('assistant', 'Noted.'),
      message('user', 'Use Artifact.'),
      message('assistant', `Another view.\n\n${view}`),
      message('user', 'Plan the rollout.'),
    ]
    expect(replyAfter(items, 0).split('\u0000')).toEqual(['Use Data app.', 'Use Artifact.'])
    expect(replyAfter(items, 4)).toBe('Plan the rollout.')
  })
})
