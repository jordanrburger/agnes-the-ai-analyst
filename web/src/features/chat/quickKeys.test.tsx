import { describe, expect, it } from 'vitest'
import { approvalChoice, quickKey, type QuickKeyEvent } from './quickKeys'

const press = (key: string, code: string, extra: Partial<QuickKeyEvent> = {}): QuickKeyEvent => ({
  key,
  code,
  altKey: false,
  ctrlKey: false,
  metaKey: false,
  shiftKey: false,
  repeat: false,
  isComposing: false,
  target: null,
  ...extra,
})

describe('quick choice keys', () => {
  it('allows on 1, denies on 2 and on Esc, and ignores everything else', () => {
    expect(approvalChoice(quickKey(press('1', 'Digit1')))).toBe('allow')
    expect(approvalChoice(quickKey(press('2', 'Numpad2')))).toBe('deny')
    expect(approvalChoice(quickKey(press('Escape', 'Escape')))).toBe('deny')
    expect(approvalChoice(quickKey(press('3', 'Digit3')))).toBeNull()
    expect(approvalChoice(quickKey(press('Enter', 'Enter')))).toBeNull()
    expect(approvalChoice(quickKey(press('1', 'Digit1', { metaKey: true })))).toBeNull()
    expect(approvalChoice(quickKey(press('1', 'Digit1', { repeat: true })))).toBeNull()
  })

  it('leaves digits and Enter typed into a field alone but still reads Esc there', () => {
    const field = document.createElement('input')
    expect(quickKey(press('1', 'Digit1', { target: field }))).toBeNull()
    expect(quickKey(press('Enter', 'Enter', { target: field }))).toBeNull()
    expect(quickKey(press('Escape', 'Escape', { target: field }))).toEqual({
      kind: 'escape',
      fromField: true,
    })
  })
})
