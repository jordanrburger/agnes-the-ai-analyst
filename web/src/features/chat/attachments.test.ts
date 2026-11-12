import { describe, expect, it } from 'vitest'
import {
  addRefusal,
  composeText,
  keepForChat,
  matchUpload,
  needsCarry,
  readyAttachment,
  safeUploadName,
  stripLines,
} from './attachments'

const ready = (id: string, name: string, chat: string | null) =>
  readyAttachment(id, {
    uploadName: name,
    path: `uploads/${name}`,
    kind: 'document',
    uploadChatId: chat,
  })

describe('attachments', () => {
  it('names a pasted screenshot with a timestamp and rebuilds unsafe names', () => {
    const at = new Date(2026, 8, 1, 10, 15, 30)
    expect(safeUploadName('image.png', 'image/png', at, 3)).toBe('pasted-20260901-101530-3.png')
    expect(safeUploadName('Snímek obrazovky v 10.15.png', '', at, 4)).toBe(
      'Sn_mek_obrazovky_v_10.15-20260901-101530-4.png',
    )
  })

  it('states the attachment limits', () => {
    expect(addRefusal(8)).toBe('Up to 8 attachments per message.')
    expect(addRefusal(0, { name: 'big.pdf', size: 21 * 1024 * 1024 })).toBe(
      'big.pdf is over the 20 MB attachment limit.',
    )
    expect(addRefusal(2, { name: 'a.pdf', size: 10 })).toBeNull()
  })

  it('composes and strips the upload lines without doubling them', () => {
    const file = ready('1', 'a.pdf', 'c1')
    const composed = composeText('Look', [file])
    expect(composed).toContain('[Attached file: uploads/a.pdf')
    expect(composeText(composed, [file])).toBe(composed)
    expect(stripLines(composed, [file])).toBe('Look')
  })

  it('carries only uploads that belong to another conversation', () => {
    const here = ready('1', 'a.pdf', 'c1')
    const there = ready('2', 'b.pdf', 'c0')
    expect(needsCarry(here, 'c1')).toBe(false)
    expect(needsCarry(there, 'c1')).toBe(true)
    const rows = [
      { id: 'u1', filename: 'b.pdf', owner_chat_id: 'c0', visible_chat_ids: ['c0'] },
      { id: 'u2', filename: 'b.pdf', owner_chat_id: 'c9', visible_chat_ids: ['c9'] },
    ]
    expect(matchUpload(rows, there)?.id).toBe('u1')
  })

  it('leaves behind chips scoped to another conversation', () => {
    const items = [ready('1', 'a.pdf', 'c1'), ready('2', 'b.pdf', 'c0')]
    expect(keepForChat(items, 'c1').map((i) => i.id)).toEqual(['1'])
    expect(keepForChat(items, null)).toEqual([])
  })
})
