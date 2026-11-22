import { act, render, screen } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import type { AgentConversationHost } from '../agent-conversation/host'
import { ConversationPane, type ConversationPaneProps } from './ConversationPane'

const hosts = new Map<string, AgentConversationHost>()
const mounts: string[] = []

vi.mock('./AgentChat', () => ({
  AgentChat: ({ agentRef, host }: { agentRef: string; host: AgentConversationHost }) => {
    hosts.set(agentRef, host)
    useEffect(() => {
      mounts.push(agentRef)
    }, [agentRef])
    return (
      <button type="button" data-agent-panel-toggle="">
        {`Panel of ${agentRef}`}
      </button>
    )
  },
}))

const api = createApiClient('csrf-test', 'http://localhost')
const bootstrap = {} as Bootstrap

function pane(props: Partial<ConversationPaneProps> = {}) {
  return (
    <ConversationPane
      api={api}
      bootstrap={bootstrap}
      agentId="a1"
      agentName="Close checker"
      fullScreen={false}
      panelOpen={false}
      onPanel={vi.fn()}
      onClose={vi.fn()}
      {...props}
    />
  )
}

const host = (agent: string) => hosts.get(agent)!

afterEach(() => {
  hosts.clear()
  mounts.length = 0
  document.querySelectorAll('[data-agent-row]').forEach((el) => el.remove())
})

describe('ConversationPane · closing the agent panel', () => {
  it('hands focus back to the panel toggle inside the conversation', () => {
    const view = render(pane({ panelOpen: true }))
    ;(document.activeElement as HTMLElement | null)?.blur()
    view.rerender(pane({ panelOpen: false }))
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Panel of a1' }))
  })

  it('leaves focus alone when it is still somewhere on the page', () => {
    const other = document.createElement('button')
    document.body.appendChild(other)
    const view = render(pane({ panelOpen: true }))
    other.focus()
    view.rerender(pane({ panelOpen: false }))
    expect(document.activeElement).toBe(other)
    other.remove()
  })
})

describe('ConversationPane · talking to the conversation', () => {
  it('passes the panel and menu requests of the shown conversation to the page', () => {
    const onPanel = vi.fn()
    const onShare = vi.fn()
    const onAgentDeleted = vi.fn()
    render(pane({ onPanel, onShare, onAgentDeleted }))
    act(() => {
      host('a1').onPanel('toggle')
      host('a1').actions.share()
      host('a1').onAgentDeleted('a1')
    })
    expect(onPanel).toHaveBeenCalledWith('toggle')
    expect(onShare).toHaveBeenCalled()
    expect(onAgentDeleted).toHaveBeenCalledWith('a1')
  })
})

describe('ConversationPane · switching between agents', () => {
  it('keeps recent conversations mounted and brings them back without a reload', () => {
    const view = render(pane())
    for (const agentId of ['b2', 'c3', 'a1', 'd4', 'b2']) view.rerender(pane({ agentId }))
    expect(mounts).toEqual(['a1', 'b2', 'c3', 'd4'])
    expect(view.container.querySelector('iframe')).toBeNull()
    view.rerender(pane({ agentId: 'e5' }))
    expect(mounts).toEqual(['a1', 'b2', 'c3', 'd4', 'e5'])
    view.rerender(pane({ agentId: 'c3' }))
    expect(mounts.at(-1)).toBe('c3')
    expect(screen.getAllByRole('button', { hidden: true })).toHaveLength(4)
  })

  it('ignores a hidden conversation and replays its session once it is shown again', () => {
    const onSession = vi.fn()
    const view = render(pane({ onSession }))
    view.rerender(pane({ agentId: 'b2', onSession }))
    act(() => host('a1').onSession('s-a1', false))
    expect(onSession).not.toHaveBeenCalled()
    view.rerender(pane({ agentId: 'a1', onSession }))
    expect(onSession).toHaveBeenCalledWith('s-a1', false)
  })
})
