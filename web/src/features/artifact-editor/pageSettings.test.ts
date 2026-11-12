import { describe, expect, it } from 'vitest'
import {
  readDesignSystem,
  readPageSettings,
  writeDesignSystem,
  writeFont,
  writeWidth,
} from './pageSettings'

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

  it('stores a named family by its key and refuses keys the typography does not list', () => {
    const named = writeFont(HEADER, 'heading', 'playfair-display') ?? ''
    expect(readPageSettings(named).heading).toBe('playfair-display')
    expect(readPageSettings('---\nagnes:\n  font:\n    body: __proto__\n---\n\n').body).toBe(
      'default',
    )
    expect(writeFont(named, 'body', 'lato')).not.toBeNull()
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

describe('the design system in the document header', () => {
  const REF = 'ds_abc123@4'

  it('tells absent, cleared, pinned and unreadable apart', () => {
    const header = (value: string) => `---\nagnes:\n  design_system: ${value}\n---\n\n`
    expect(readDesignSystem('')).toEqual({ kind: 'absent' })
    expect(readDesignSystem(HEADER)).toEqual({ kind: 'absent' })
    for (const empty of ['null', '~', ''])
      expect(readDesignSystem(header(empty))).toEqual({ kind: 'none' })
    expect(readDesignSystem(header(REF))).toEqual({ kind: 'ref', ref: REF })
    expect(readDesignSystem(header(`"${REF}"`))).toEqual({ kind: 'ref', ref: REF })
    for (const other of ['"null"', 'brand@4', '5', '[ds_a@1]'])
      expect(readDesignSystem(header(other))).toEqual({ kind: 'other' })
    expect(readDesignSystem('---\nagnes: {design_system: ds_abc@1}\n---\n\n')).toEqual({
      kind: 'ref',
      ref: 'ds_abc@1',
    })
  })

  it('pins a version, clears it with a literal null and keeps every other key', () => {
    const pinned = writeDesignSystem(HEADER, REF) ?? ''
    expect(readDesignSystem(pinned)).toEqual({ kind: 'ref', ref: REF })
    expect(pinned).toContain('extra: keep me')
    const repinned = writeDesignSystem(pinned, 'ds_abc123@5') ?? ''
    expect(readDesignSystem(repinned)).toEqual({ kind: 'ref', ref: 'ds_abc123@5' })
    const cleared = writeDesignSystem(repinned, 'none') ?? ''
    expect(cleared).toMatch(/design_system: null\n/)
    expect(readDesignSystem(cleared)).toEqual({ kind: 'none' })
    expect(cleared).toContain('extra: keep me')
    expect(cleared).toContain('mode: slides')
    expect(writeDesignSystem(cleared, 'none')).toBe(cleared)
    expect(writeDesignSystem(HEADER, 'none')).toBe(HEADER)
  })

  it('replaces a quoted "null" string and writes an explicit null over an inherited design system', () => {
    const quoted = '---\nagnes:\n  design_system: "null"\n---\n\n'
    const fixed = writeDesignSystem(quoted, 'none') ?? ''
    expect(fixed).toMatch(/design_system: null\n/)
    expect(readDesignSystem(fixed)).toEqual({ kind: 'none' })
    expect(writeDesignSystem(HEADER, 'none', true)).toMatch(/design_system: null\n/)
  })

  it('refuses a slug and a header it cannot edit', () => {
    expect(writeDesignSystem(HEADER, 'brand@4')).toBeNull()
    expect(writeDesignSystem('---\nagnes: &a\n  mode: slides\n---\n\n', REF)).toBeNull()
  })
})
