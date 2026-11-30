import { describe, expect, it } from 'vitest'
import type { Attachment } from './attachments'
import { EMPTY_TAKEN } from './attachments'
import { queueDesignerPrompt } from './designerQueue'

const file = { id: 'a1' } as Attachment
const other = { id: 'a2' } as Attachment

describe('queued designer prompts', () => {
  it('keep only the attachments they were queued with', () => {
    const first = queueDesignerPrompt(null, 'fix it')
    expect(first.taken).toBe(EMPTY_TAKEN)
    const second = queueDesignerPrompt(first, 'and this', { uploads: [file], artifacts: [] })
    const third = queueDesignerPrompt(second, 'again', EMPTY_TAKEN)
    expect(third.text).toBe('fix it\n\nand this\n\nagain')
    expect(third.taken.uploads).toEqual([file])
    expect(
      queueDesignerPrompt(third, 'x', { uploads: [other], artifacts: [] }).taken.uploads,
    ).toEqual([file, other])
  })
})
