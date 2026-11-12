import { describe, expect, it } from 'vitest'
import { acceptBody, nextActionsOf } from './nextActions'

describe('nextActionsOf', () => {
  it('reads dash and star items from a closed fence, capped at three', () => {
    const text = 'Answer\n```next_actions\n- One\n* Two\n- Three\n- Four\n```\n'
    expect(nextActionsOf(text)).toEqual(['One', 'Two', 'Three'])
  })

  it('ignores a fence that has not closed yet', () => {
    expect(nextActionsOf('Answer\n```next_actions\n- One\n')).toEqual([])
  })

  it('finds nothing without the fence', () => {
    expect(nextActionsOf('Plain answer')).toEqual([])
  })
})

describe('acceptBody', () => {
  it('flags an edited suggestion', () => {
    expect(acceptBody({ text: 'Why?', turnId: 't1' }, 'Why so?')?.edited).toBe(true)
    expect(acceptBody({ text: 'Why?', turnId: 't1' }, ' Why? ')?.edited).toBe(false)
  })

  it('records nothing without a turn id', () => {
    expect(acceptBody({ text: 'Why?', turnId: null }, 'Why?')).toBeNull()
  })
})
