import { act, renderHook } from '@testing-library/react'
import { useEffect } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { AskAnswer } from '../ask-dock/useAskThread'
import { useAgnesHold, type AgnesHoldLink } from './agnesHold'

const answer = (status: AskAnswer['status']): AskAnswer => ({
  question: 'Shorten the intro',
  text: status === 'done' ? 'Done.' : '',
  status,
  note: '',
  chatId: 'c1',
  turnId: 't1',
  error: null,
  approval: null,
})

function setup(saved: boolean) {
  const order: string[] = []
  const link: { current: AgnesHoldLink } = {
    current: {
      flush: vi.fn(async () => {
        order.push('flush')
        return saved
      }),
      reload: vi.fn(async () => {
        order.push('reload')
      }),
      revision: () => 4,
    },
  }
  const hook = renderHook(
    ({ current }: { current: AskAnswer | null }) => {
      const hold = useAgnesHold(link, 'Agnes')
      const { observe } = hold
      useEffect(() => observe(current), [observe, current])
      return hold
    },
    { initialProps: { current: null as AskAnswer | null } },
  )
  return { hook, link, order }
}

describe('Agnes changing an open draft', () => {
  it('keeps the page editable for a plain question', async () => {
    const { hook } = setup(true)
    await act(async () => {
      await hook.result.current.beforeAsk()
    })
    hook.rerender({ current: answer('working') })
    act(() => hook.result.current.onTool('mcp__agnes__artifact_outline'))
    expect(hook.result.current.held).toBe(false)
    await act(async () => hook.rerender({ current: answer('done') }))
    expect(hook.result.current.held).toBe(false)
  })

  it('freezes when Agnes starts changing the page, saves the typing, then loads the new draft', async () => {
    const { hook, order } = setup(true)
    await act(async () => {
      await hook.result.current.beforeAsk()
    })
    expect(hook.result.current.held).toBe(false)
    hook.rerender({ current: answer('working') })
    await act(async () => hook.result.current.onTool('mcp__agnes__artifact_edit'))
    expect(hook.result.current.held).toBe(true)
    await act(async () => hook.rerender({ current: answer('done') }))
    expect(order).toEqual(['flush', 'flush', 'reload'])
    expect(hook.result.current.held).toBe(false)
  })

  it('does not send while the latest typing is unsaved', async () => {
    const { hook, link } = setup(false)
    let sent = true
    await act(async () => {
      sent = await hook.result.current.beforeAsk()
    })
    expect(sent).toBe(false)
    expect(hook.result.current.held).toBe(false)
    expect(hook.result.current.note).not.toBeNull()
    expect(link.current.reload).not.toHaveBeenCalled()
  })

  it('holds Undo the same way and restores against the saved revision', async () => {
    const { hook, order } = setup(true)
    const restore = vi.fn(async (revision: number) => {
      order.push(`restore ${revision}`)
    })
    await act(async () => {
      await hook.result.current.around(restore)
    })
    expect(order).toEqual(['flush', 'restore 4', 'reload'])
    expect(hook.result.current.held).toBe(false)
  })
})
