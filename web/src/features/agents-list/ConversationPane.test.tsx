import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  AGENT_DELETED_MESSAGE,
  PANEL_FOCUS_MESSAGE,
  PANEL_READY_MESSAGE,
  SESSION_MESSAGE,
} from '../agent-conversation/model'
import { ConversationPane } from './ConversationPane'

function pane(panelOpen: boolean) {
  return (
    <ConversationPane
      agentId="a1"
      agentName="Close checker"
      fullScreen={false}
      panelOpen={panelOpen}
      onPanel={vi.fn()}
      onClose={vi.fn()}
    />
  )
}

function row() {
  const link = document.createElement('a')
  link.href = '/agents?open=a1'
  link.dataset.agentRow = 'a1'
  document.body.appendChild(link)
  return link
}

afterEach(() => {
  document.querySelectorAll('[data-agent-row]').forEach((el) => el.remove())
})

describe('ConversationPane · closing the agent panel', () => {
  it('hands focus back to the panel toggle inside the conversation', () => {
    const view = render(pane(true))
    const iframe = view.container.querySelector('iframe')!
    const frame = iframe.contentWindow!
    const post = vi.spyOn(frame, 'postMessage')
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          source: frame,
          data: { type: PANEL_READY_MESSAGE },
        }),
      )
    })
    ;(document.activeElement as HTMLElement | null)?.blur()
    view.rerender(pane(false))
    expect(post).toHaveBeenCalledWith({ type: PANEL_FOCUS_MESSAGE }, window.location.origin)
    expect(document.activeElement).toBe(iframe)
  })

  it('falls back to the agent row when the conversation is not ready', () => {
    const link = row()
    const view = render(pane(true))
    view.rerender(pane(false))
    expect(document.activeElement).toBe(link)
  })

  it('leaves focus alone when it is still somewhere on the page', () => {
    const link = row()
    const other = document.createElement('button')
    document.body.appendChild(other)
    const view = render(pane(true))
    other.focus()
    view.rerender(pane(false))
    expect(document.activeElement).toBe(other)
    expect(document.activeElement).not.toBe(link)
    other.remove()
  })
})

describe('ConversationPane · deleting the open agent from its chat', () => {
  it('reports the deleted agent id to the page', () => {
    const onAgentDeleted = vi.fn()
    const view = render(
      <ConversationPane
        agentId="a1"
        agentName="Close checker"
        fullScreen={false}
        panelOpen
        onPanel={vi.fn()}
        onClose={vi.fn()}
        onAgentDeleted={onAgentDeleted}
      />,
    )
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          source: view.container.querySelector('iframe')!.contentWindow,
          data: { type: AGENT_DELETED_MESSAGE, agentId: 'a1' },
        }),
      )
    })
    expect(onAgentDeleted).toHaveBeenCalledWith('a1')
  })
})

describe('ConversationPane · switching between agents', () => {
  function agent(agentId: string, onSession = vi.fn(), mainSessionId?: string) {
    return (
      <ConversationPane
        agentId={agentId}
        agentName={agentId}
        mainSessionId={mainSessionId}
        fullScreen={false}
        panelOpen={false}
        onPanel={vi.fn()}
        onClose={vi.fn()}
        onSession={onSession}
      />
    )
  }
  const post = (source: Window, data: Record<string, unknown>) =>
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', { origin: window.location.origin, source, data }),
      )
    })

  it('keeps the previous conversation loaded and brings it back without a reload', () => {
    const view = render(agent('a1', vi.fn(), 's-main'))
    const first = view.container.querySelector('iframe')!
    expect(first.getAttribute('src')).toBe('/chat?agent=a1&session=s-main&embedded=1')
    view.rerender(agent('b2'))
    const frames = view.container.querySelectorAll('iframe')
    expect(frames).toHaveLength(2)
    expect(first.closest('[inert]')).not.toBeNull()
    view.rerender(agent('a1'))
    expect(view.container.querySelectorAll('iframe')[0]).toBe(first)
    expect(first.closest('[inert]')).toBeNull()
    view.rerender(agent('c3'))
    expect(view.container.querySelectorAll('iframe')).toHaveLength(2)
    expect(view.container.querySelectorAll('iframe')[0]).toBe(first)
  })

  it('ignores a hidden conversation and replays its session once it is shown again', () => {
    const onSession = vi.fn()
    const view = render(agent('a1', onSession))
    const first = view.container.querySelector('iframe')!.contentWindow!
    view.rerender(agent('b2', onSession))
    post(first, { type: SESSION_MESSAGE, agentId: 'a1', sessionId: 's-a1', pinned: false })
    expect(onSession).not.toHaveBeenCalled()
    post(first, { type: PANEL_READY_MESSAGE })
    view.rerender(agent('a1', onSession))
    expect(onSession).toHaveBeenCalledWith('s-a1', false)
  })
})
