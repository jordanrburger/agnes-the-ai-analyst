import { describe, expect, it } from 'vitest'
import { isAnswering } from './useAnswering'

describe('isAnswering', () => {
  it('flags only a running app that did not respond', () => {
    expect(isAnswering({ state: 'running', ready: false })).toBe(false)
    expect(isAnswering({ state: 'running', ready: true })).toBe(true)
    expect(isAnswering({ state: 'deploying', ready: false })).toBe(true)
    expect(isAnswering(undefined)).toBeNull()
  })

  it('does not flag an app when Agnes could not reach the service that runs it', () => {
    expect(isAnswering({ state: 'running', ready: false, checked: false })).toBeNull()
  })
})
