import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  continueTopicError,
  deleteTopicError,
  topicMenuHead,
  topicMenuTail,
  topicTitle,
} from './topicMenu'

const handlers = () => ({
  onNew: vi.fn(),
  onRename: vi.fn(),
  onDone: vi.fn(),
  onDelete: vi.fn(),
  onMain: vi.fn(),
})

const labels = (items: { label: string }[]) => items.map((item) => item.label)

describe('topic menu', () => {
  it('starts the main conversation menu with New topic', () => {
    const h = handlers()
    const head = topicMenuHead({ topicsOn: true, kind: 'main', closed: false, ...h })
    expect(labels(head)).toEqual(['New topic'])
    head[0]?.onSelect?.()
    expect(h.onNew).toHaveBeenCalled()
    expect(topicMenuTail({ topicsOn: true, kind: 'main', closed: false, ...h })).toEqual([])
  })

  it('offers rename, done and delete in an open topic', () => {
    const h = handlers()
    const input = { topicsOn: true, kind: 'topic' as const, closed: false, ...h }
    expect(labels(topicMenuHead(input))).toEqual([
      'New topic',
      'Back to main conversation',
      'Rename topic…',
      'Mark done',
    ])
    const tail = topicMenuTail(input)
    expect(labels(tail)).toEqual(['Delete topic…'])
    expect(tail[0]).toMatchObject({ danger: true, separator: true })
  })

  it('offers only New topic and delete in a done topic', () => {
    const input = { topicsOn: true, kind: 'topic' as const, closed: true, ...handlers() }
    expect(labels(topicMenuHead(input))).toEqual(['New topic', 'Back to main conversation'])
    expect(labels(topicMenuTail(input))).toEqual(['Delete topic…'])
  })

  it('goes back to the main conversation from a topic', () => {
    const h = handlers()
    const back = topicMenuHead({ topicsOn: true, kind: 'topic', closed: false, ...h }).find(
      (item) => item.label === 'Back to main conversation',
    )
    back?.onSelect?.()
    expect(h.onMain).toHaveBeenCalled()
  })

  it('offers nothing when topics are off', () => {
    const input = { topicsOn: false, kind: 'topic' as const, closed: false, ...handlers() }
    expect(topicMenuHead(input)).toEqual([])
    expect(topicMenuTail(input)).toEqual([])
  })

  it('names an untitled topic New topic', () => {
    expect(topicTitle(null)).toBe('New topic')
    expect(topicTitle('Q3 close')).toBe('Q3 close')
  })

  it('explains why a task topic cannot be deleted', () => {
    const err = new ApiError('409', 409, [], { code: 'topic_has_task' }, '')
    expect(deleteTopicError(err)).toBe(
      "This topic receives an agent task's results. Mark it done instead.",
    )
    expect(deleteTopicError(new Error('x'))).toBe('The topic could not be deleted. Try again.')
  })
})

describe('continue errors', () => {
  it('says why an answer cannot be continued', () => {
    const err = (code: string, extra = {}) => new ApiError('409', 409, [], { code, ...extra }, '')
    expect(continueTopicError(err('turn_running'))).toBe(
      'Wait for this answer to finish, then try again.',
    )
    expect(continueTopicError(err('session_restricted'))).toBe(
      'This conversation is held as sensitive, so it cannot be continued in a topic.',
    )
    expect(continueTopicError(err('topic_limit_reached', { limit: 20 }))).toBe(
      'You already have 20 open topics with this agent. Mark one done to open another.',
    )
  })
})
