import { describe, expect, it } from 'vitest'
import {
  attachMeta,
  fileFromText,
  imageUploadName,
  judgeFile,
  judgeText,
  longTextToFile,
  splitLongPaste,
} from './attachments'

const idle = { busy: false, noModel: false, engine: true }
const file = (name: string, size = 100, type = '') => ({ name, size, type })

describe('judgeFile', () => {
  it('takes text kinds and screenshots on the engine', () => {
    expect(judgeFile(file('notes.md'), idle)).toEqual({ take: 'text' })
    expect(judgeFile(file('shot.png', 100, 'image/png'), idle)).toEqual({ take: 'image' })
  })

  it('names the reason it refuses', () => {
    const refusal = (name: string, context = idle, size = 100) => {
      const verdict = judgeFile(file(name, size), context)
      return verdict.take === false ? verdict.message : ''
    }
    expect(refusal('brief.pdf')).toMatch(/^brief\.pdf can’t be read here yet/)
    expect(refusal('data.zip')).toContain(
      'Markdown, plain text, logs, SQL, CSV, TSV, JSON or YAML files and screenshots',
    )
    expect(refusal('big.md', idle, 600 * 1024)).toMatch(/^That file is 600 KB, over the 512 KB/)
    expect(refusal('shot.png', { ...idle, engine: false })).toMatch(/^A screenshot needs/)
    expect(refusal('a.md', { ...idle, busy: true })).toBe(
      'One moment — the assistant is still answering.',
    )
  })
})

describe('text attachments', () => {
  it('clips at 20,000 characters and says so', () => {
    const long = fileFromText('a.md', 'word '.repeat(5000))
    expect(long.truncated).toBe(true)
    expect(attachMeta(long)).toBe('first 20,000 of 25,000 characters')
    expect(attachMeta(fileFromText('b.md', 'one two'))).toBe('2 words')
  })

  it('refuses empty and garbled text', () => {
    expect(judgeText('  ')).toBe('That file read as empty.')
    expect(judgeText('�'.repeat(20))).toMatch(/^That file is not UTF-8 text/)
  })

  it('turns a message past the limit into notes', () => {
    const converted = longTextToFile('x'.repeat(20001), false)
    expect(converted.ok && converted.file.name).toBe('Pasted text')
    expect(longTextToFile('x'.repeat(20001), true).ok).toBe(false)
  })

  it('keeps the typed part of a long paste as the message when it fits', () => {
    expect(splitLongPaste('hello ', 6, 6, 'y'.repeat(20000))).toEqual({
      notes: 'y'.repeat(20000),
      keep: 'hello ',
    })
    expect(splitLongPaste('short', 5, 5, ' paste')).toBeNull()
  })

  it('renames screenshots safely', () => {
    expect(imageUploadName({ name: 'image.png', type: 'image/png', size: 1 }, 35)).toBe(
      'screenshot-z.png',
    )
  })
})
