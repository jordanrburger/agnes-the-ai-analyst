import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { CreatedAgentLink } from './CreatedAgentLink'
import { AGENT_CONVERSATIONS_UPDATED, reloadRail } from './railBridge'

const framedIn = (origin: string) => {
  const parentDocument = document.implementation.createHTMLDocument('agents')
  const history = { reload: vi.fn() }
  const parent = {
    location: { origin, assign: vi.fn() },
    document: parentDocument,
    railChatHistory: history,
  }
  vi.spyOn(window, 'parent', 'get').mockReturnValue(parent as unknown as Window)
  const updated = vi.fn()
  parentDocument.addEventListener(AGENT_CONVERSATIONS_UPDATED, updated)
  return { history, updated, parent }
}

describe('reloadRail', () => {
  afterEach(() => vi.restoreAllMocks())

  it('refreshes the rails of the page that frames the chat', () => {
    const { history, updated } = framedIn(window.location.origin)
    reloadRail()
    expect(history.reload).toHaveBeenCalledTimes(1)
    expect(updated).toHaveBeenCalledTimes(1)
  })

  it('leaves a page from another origin alone', () => {
    const { history, updated } = framedIn('https://elsewhere.example')
    reloadRail()
    expect(history.reload).not.toHaveBeenCalled()
    expect(updated).not.toHaveBeenCalled()
  })

  it('opens a newly created agent conversation outside the source agent frame', () => {
    const { parent } = framedIn(window.location.origin)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CreatedAgentLink
          agent={{
            agentId: 'new-agent',
            name: 'Invoice reviewer',
            conversationId: 'new-conversation',
            href: '/chat?session=new-conversation',
            undoAvailable: false,
          }}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    fireEvent.click(screen.getByRole('link', { name: /Invoice reviewer/ }))
    expect(parent.location.assign).toHaveBeenCalledWith('/chat?session=new-conversation')
  })

  it.each([
    [false, 0],
    [true, 1],
  ])('refreshes the rail for a created agent only when it arrived live (%s)', (live, n) => {
    const { history } = framedIn(window.location.origin)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CreatedAgentLink
          live={live}
          agent={{
            agentId: 'new-agent',
            name: 'Invoice reviewer',
            conversationId: 'new-conversation',
            href: '/chat?session=new-conversation',
            undoAvailable: false,
          }}
        />
      </QueryClientProvider>,
    )
    expect(history.reload).toHaveBeenCalledTimes(n)
  })

  it('refreshes the rail once for a live created agent, also when its card mounts again', () => {
    const { history } = framedIn(window.location.origin)
    const card = () => (
      <QueryClientProvider client={new QueryClient()}>
        <CreatedAgentLink
          live
          agent={{
            agentId: 'remounted-agent',
            name: 'Remounted reviewer',
            conversationId: 'remounted-conversation',
            href: '/chat?session=remounted-conversation',
            undoAvailable: false,
          }}
        />
      </QueryClientProvider>
    )
    render(card()).unmount()
    render(card())
    expect(history.reload).toHaveBeenCalledTimes(1)
  })
})
