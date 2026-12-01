import { describe, expect, it, vi } from 'vitest'
import { agentRowMenu } from './agentRowMenu'

const labels = (items: { label: string }[]) => items.map((i) => i.label)

describe('agent row menu', () => {
  it('starts with New topic and Copy transcript, then the agent items', () => {
    const onNewTopic = vi.fn()
    const items = agentRowMenu({
      topicsOn: true,
      onNewTopic,
      onCopyTranscript: vi.fn(),
      rowItems: [{ label: 'Mark as unread', onSelect: vi.fn() }],
      agentItems: [
        { label: 'Share…', onSelect: vi.fn() },
        { label: 'Delete…', danger: true },
      ],
    })
    expect(labels(items)).toEqual([
      'New topic',
      'Copy transcript',
      'Mark as unread',
      'Share…',
      'Delete…',
    ])
    expect(items[2]).toMatchObject({ separator: true })
    items[0]?.onSelect?.()
    expect(onNewTopic).toHaveBeenCalled()
  })

  it('leaves out New topic when topics are off and Copy transcript without a conversation', () => {
    const items = agentRowMenu({
      topicsOn: false,
      onNewTopic: vi.fn(),
      onCopyTranscript: undefined,
      rowItems: [],
      agentItems: [{ label: 'Duplicate', onSelect: vi.fn() }],
    })
    expect(labels(items)).toEqual(['Duplicate'])
  })
})
