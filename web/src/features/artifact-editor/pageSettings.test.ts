import { describe, expect, it } from 'vitest'
import { readPageSettings, writeFont, writeWidth } from './pageSettings'

const HEADER = '---\ntitle: Report\nagnes:\n  mode: slides\n  extra: keep me\n---\n\n'

describe('page settings in the document header', () => {
  it('reads defaults from a bare document and ignores values it does not know', () => {
    expect(readPageSettings('')).toEqual({ heading: 'default', body: 'default', width: 'normal' })
    const odd = '---\nagnes:\n  font:\n    heading: comic\n  width: huge\n---\n\n'
    expect(readPageSettings(odd)).toEqual({ heading: 'default', body: 'default', width: 'normal' })
  })

  it('writes choices and keeps every other key', () => {
    const font = writeFont(HEADER, 'body', 'serif') ?? ''
    const wide = writeWidth(font, 'wide') ?? ''
    expect(readPageSettings(wide)).toEqual({ heading: 'default', body: 'serif', width: 'wide' })
    expect(wide).toContain('title: Report')
    expect(wide).toContain('extra: keep me')
    expect(wide).toContain('mode: slides')
  })

  it('removes a choice that goes back to the default', () => {
    const set = writeWidth(writeFont('', 'heading', 'sans') ?? '', 'full') ?? ''
    const cleared = writeWidth(writeFont(set, 'heading', 'default') ?? '', 'normal')
    expect(cleared).toBe('')
  })

  it('refuses to rewrite a font entry that holds keys or values it does not own', () => {
    const custom = '---\nagnes:\n  font:\n    heading: serif\n    size: 9\n---\n\n'
    expect(writeFont(custom, 'body', 'sans')).toBeNull()
    const scalar = '---\nagnes:\n  font: serif\n---\n\n'
    expect(writeFont(scalar, 'body', 'sans')).toBeNull()
    expect(writeWidth(custom, 'wide')).not.toBeNull()
  })

  it('reads the choices from a header written in flow style', () => {
    const flow = '---\nagnes: {font: {body: serif, heading: sans}, width: wide}\n---\n\n'
    expect(readPageSettings(flow)).toEqual({ heading: 'sans', body: 'serif', width: 'wide' })
    const changed = writeFont(flow, 'heading', 'default') ?? ''
    expect(readPageSettings(changed)).toEqual({ heading: 'default', body: 'serif', width: 'wide' })
  })

  it('refuses to rewrite font values it cannot keep exactly', () => {
    for (const heading of ['[serif]', '7', 'null', '{a: 1}']) {
      const header = `---\nagnes:\n  font:\n    heading: ${heading}\n---\n\n`
      expect(writeFont(header, 'body', 'serif')).toBeNull()
    }
    const quoted = '---\nagnes:\n  font:\n    heading: "serif"\n---\n\n'
    expect(readPageSettings(writeFont(quoted, 'body', 'sans') ?? '').body).toBe('sans')
  })

  it('refuses a header it cannot edit safely', () => {
    expect(writeWidth('---\nagnes: &a\n  mode: slides\n---\n\n', 'wide')).toBeNull()
  })
})
