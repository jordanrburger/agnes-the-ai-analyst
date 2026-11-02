import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useTopicFirstShowRun, type TopicFirstShowRun } from './useTopicFirstShowRun'

const setup = (overrides: Partial<TopicFirstShowRun>) => {
  const props: TopicFirstShowRun = {
    topicAgent: null,
    runsReady: true,
    showRun: vi.fn(),
    liveSession: vi.fn(async () => 'live-1'),
    openSession: vi.fn(),
    onMissing: vi.fn(),
    ...overrides,
  }
  const hook = renderHook((p: TopicFirstShowRun) => useTopicFirstShowRun(p), {
    initialProps: props,
  })
  return { props, hook }
}

describe('useTopicFirstShowRun', () => {
  it('shows the run in place outside a topic', () => {
    const { props, hook } = setup({})
    hook.result.current('r1')
    expect(props.showRun).toHaveBeenCalledWith('r1')
    expect(props.liveSession).not.toHaveBeenCalled()
  })

  it('opens the main conversation from a topic and shows the run once its runs load', async () => {
    const { props, hook } = setup({ topicAgent: 'close-checker', runsReady: false })
    act(() => hook.result.current('r1'))
    await waitFor(() => expect(props.openSession).toHaveBeenCalledWith('live-1'))
    expect(props.showRun).not.toHaveBeenCalled()
    hook.rerender({ ...props, topicAgent: null, runsReady: true })
    expect(props.showRun).toHaveBeenCalledWith('r1')
    expect(props.onMissing).not.toHaveBeenCalled()
  })

  it('falls back to the run details when the agent has no main conversation', async () => {
    const { props, hook } = setup({
      topicAgent: 'close-checker',
      runsReady: false,
      liveSession: vi.fn(async () => null),
    })
    act(() => hook.result.current('r1'))
    await waitFor(() => expect(props.onMissing).toHaveBeenCalledWith('r1'))
    expect(props.openSession).not.toHaveBeenCalled()
  })
})
