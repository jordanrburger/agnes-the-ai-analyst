import { beforeEach, describe, expect, it } from 'vitest'
import {
  openTopicsOf,
  readTopicExpansion,
  topicsExpanded,
  withTopicExpansion,
} from './topicExpansion'

describe('topic expansion under an agent', () => {
  beforeEach(() => window.localStorage.clear())

  it('expands the open agent and no other by default', () => {
    expect(topicsExpanded('a1', 'a1', {})).toBe(true)
    expect(topicsExpanded('a2', 'a1', {})).toBe(false)
  })

  it('follows what the person chose, for the open agent too', () => {
    const choices = withTopicExpansion(withTopicExpansion({}, 'a1', false), 'a2', true)
    expect(topicsExpanded('a1', 'a1', choices)).toBe(false)
    expect(topicsExpanded('a2', 'a1', choices)).toBe(true)
  })

  it('remembers the choices in this browser', () => {
    withTopicExpansion({}, 'a2', true)
    expect(readTopicExpansion()).toEqual({ a2: true })
  })

  it('reads the open topics the conversations list carries', () => {
    expect(
      openTopicsOf({
        agent_id: 'a1',
        topics: [{ session_id: 't1', title: null, unread: true }],
      }),
    ).toEqual([
      {
        session_id: 't1',
        kind: 'topic',
        title: null,
        unread: true,
        closed_at: null,
        message_count: 0,
      },
    ])
    expect(openTopicsOf(undefined)).toEqual([])
  })
})
