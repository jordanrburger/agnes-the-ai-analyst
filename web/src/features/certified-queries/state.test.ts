import { describe, expect, it } from 'vitest'
import { describeDeclaration, parseTolerance, relativeToPercent, toParamValue } from './state'

describe('toParamValue', () => {
  it('refuses an integer that a JavaScript number cannot hold exactly', () => {
    const result = toParamValue({ name: 'n', type: 'int' }, '9007199254740993')
    expect(result.ok).toBe(false)
  })

  it('passes a safe integer through unchanged', () => {
    expect(toParamValue({ name: 'n', type: 'int' }, '9007199254740991')).toEqual({
      ok: true,
      value: 9007199254740991,
    })
  })
})

describe('parseTolerance', () => {
  it('sends a relative percentage to the API as a fraction', () => {
    expect(parseTolerance('0.5', '1')).toEqual({ ok: true, value: { abs: 0.5, rel: 0.01 } })
    expect(relativeToPercent(0.01)).toBe('1')
  })

  it('leaves an empty field out so the default stays exact', () => {
    expect(parseTolerance('', '')).toEqual({ ok: true, value: {} })
  })

  it('refuses a negative percentage', () => {
    expect(parseTolerance('', '-1').ok).toBe(false)
  })
})

describe('describeDeclaration', () => {
  it('tells the certifier a year_month parameter takes YYYY-MM', () => {
    const spec = { name: 'm', type: 'string', required: true, format: 'year_month' }
    expect(describeDeclaration(spec)).toBe(
      'string, required, a year and month YYYY-MM, such as 2026-01',
    )
  })
})
