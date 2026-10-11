import { describe, expect, it } from 'vitest'
import { toParamValue } from './state'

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
