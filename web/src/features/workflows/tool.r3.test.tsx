import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { useWorkflowBridge } from '../chat/useWorkflowBridge'

const OPS = [{ op: 'set', step: 'read', field: 'title', value: 'Fetch issues' }]

const preview = (id: string) =>
  ({
    type: 'tool_call',
    tool: 'mcp__agnes-foundation__workflow_edit_preview',
    tool_use_id: id,
    args: { artifact_id: 'wf-1', base_version: 4, working_copy: true, ops: OPS },
  }) as ServerFrame

const answered = (id: string, result: unknown) =>
  ({ type: 'tool_result', tool_use_id: id, is_error: false, result }) as ServerFrame

describe('a refused edit preview', () => {
  afterEach(() => vi.restoreAllMocks())

  it('is not handed to the diagram editor, while a checked one still is', () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
    post.mockClear()
    const refusal = { refused: true, checked: false, valid: false, errors: [], message: 'm' }
    hook.current.onFrame(preview('p1'))
    hook.current.onFrame(answered('p1', refusal))
    hook.current.onFrame(preview('p2'))
    hook.current.onFrame(
      answered('p2', { content: [{ type: 'text', text: JSON.stringify(refusal) }] }),
    )
    expect(post).not.toHaveBeenCalled()
    hook.current.onFrame(preview('p3'))
    hook.current.onFrame(answered('p3', { valid: true, errors: [], ops: [] }))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0]?.[0]).toMatchObject({
      type: 'agnes:workflow-proposed',
      proposalId: 'p3',
    })
  })
})
