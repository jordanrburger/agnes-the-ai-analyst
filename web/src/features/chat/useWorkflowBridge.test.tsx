import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { useWorkflowBridge } from './useWorkflowBridge'

const call = (id: string, artifact: string, tool = 'mcp__agnes__workflow_update') =>
  ({ type: 'tool_call', tool, tool_use_id: id, args: { artifact_id: artifact } }) as ServerFrame
const result = (id: string, isError = false, version?: number) =>
  ({
    type: 'tool_result',
    tool_use_id: id,
    is_error: isError,
    result: version === undefined ? {} : { artifact_id: 'wf-1', version_number: version },
  }) as ServerFrame

describe('useWorkflowBridge', () => {
  afterEach(() => vi.restoreAllMocks())

  it('tells the page only about a successful save of its own workflow, matched by call id', () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1'))
    hook.current(call('a', 'wf-1'))
    hook.current(call('b', 'wf-2'))
    hook.current(call('c', 'wf-1'))
    hook.current(call('d', 'wf-1', 'mcp__agnes__workflow_create'))
    hook.current(result('b'))
    hook.current(result('c', true))
    hook.current(result('d'))
    hook.current(result('unknown'))
    expect(post).not.toHaveBeenCalled()
    hook.current(result('a', false, 3))
    hook.current(result('a', false, 3))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:workflow-saved', artifactId: 'wf-1', version: 3 },
      window.location.origin,
    )
  })

  it('names no version when the save result does not carry one', () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1'))
    hook.current(call('a', 'wf-1'))
    hook.current(result('a'))
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:workflow-saved', artifactId: 'wf-1' },
      window.location.origin,
    )
  })
})
