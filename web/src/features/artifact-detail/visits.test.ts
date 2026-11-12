import { describe, expect, it } from 'vitest'
import { activeTimeText, scrollText, utmLinkUrl, visitLabel } from './visits'

describe('visits', () => {
  it('formats active time', () => {
    expect(activeTimeText(380)).toBe('6 min 20 s')
    expect(activeTimeText(45)).toBe('45 s')
    expect(activeTimeText(3900)).toBe('1 h 5 min')
  })

  it('picks the label from content, then campaign, then source', () => {
    expect(visitLabel({ content: 'a', campaign: 'b', source: 'c' })).toBe('a')
    expect(visitLabel({ campaign: 'b', source: 'c' })).toBe('b')
    expect(visitLabel({ source: 'c' })).toBe('c')
    expect(visitLabel({})).toBe('–')
  })

  it('says when scroll cannot be measured', () => {
    expect(scrollText({ scroll_max_pct: null, scroll_mode: 'none' })).toBe('Not measurable')
    expect(scrollText({ scroll_max_pct: 80, scroll_mode: 'document' })).toBe('80%')
  })

  it('builds a link from the filled fields only', () => {
    expect(
      utmLinkUrl('https://x.test/p/abc', { content: 'a b', source: ' ', medium: 'mail' }),
    ).toBe('https://x.test/p/abc?utm_medium=mail&utm_content=a+b')
    expect(utmLinkUrl('https://x.test/p/abc', {})).toBe('https://x.test/p/abc')
  })
})
