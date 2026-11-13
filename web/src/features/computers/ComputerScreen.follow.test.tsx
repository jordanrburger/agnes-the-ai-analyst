import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { ComputerScreen } from './ComputerScreen'
import { screenSrc, type Computer } from './model'

const computer = (over: Partial<Computer> = {}): Computer =>
  ({
    id: 'c1',
    name: 'My computer',
    status: 'running',
    ready: true,
    held: false,
    view_path: '/computers/c1/view/vnc.html',
    screens: [
      {
        display: ':100',
        agent_id: 'a1',
        agent_name: 'Analyst',
        session_id: 'chat_one',
        view_path: '/s/100',
      },
      {
        display: ':101',
        agent_id: 'a2',
        agent_name: 'Writer',
        session_id: 'chat_two',
        view_path: '/s/101',
      },
    ],
    ...over,
  }) as Computer

const shownScreen = (node: Computer, follow?: { sessionId?: string; agentId?: string }) => {
  const client = new QueryClient()
  for (const src of [
    screenSrc({ id: 'c1', view_path: '/s/100' }, false),
    screenSrc({ id: 'c1', view_path: '/s/101' }, false),
    screenSrc(node, Boolean(node.held)),
  ])
    client.setQueryData(['computers', 'c1', 'screen-probe', src], true)
  render(
    <QueryClientProvider client={client}>
      <ComputerScreen computer={node} follow={follow} />
    </QueryClientProvider>,
  )
  return screen.queryByTitle(/^Screen of /)?.getAttribute('title')
}

describe('a computer screen beside a conversation', () => {
  it('shows the screen of the conversation that is watching it', () => {
    expect(shownScreen(computer(), { sessionId: 'chat_two', agentId: 'a1' })).toBe(
      'Screen of Writer',
    )
  })

  it('falls back to the agent’s screen, then to the owner’s', () => {
    expect(shownScreen(computer(), { sessionId: 'chat_gone', agentId: 'a1' })).toBe(
      'Screen of Analyst',
    )
  })

  it('shows the owner’s screen while the owner has control', () => {
    expect(shownScreen(computer({ held: true }), { sessionId: 'chat_two' })).toBe(
      'Screen of My computer',
    )
  })

  it('hands the owner the screen of the agent that asked, and only that one', () => {
    const node = computer({
      held: true,
      held_screen: {
        display: ':101',
        agent_id: 'a2',
        agent_name: 'Writer',
        session_id: 'chat_two',
        view_path: '/s/101',
      },
    })
    const client = new QueryClient()
    for (const src of [
      screenSrc({ id: 'c1', view_path: '/s/100' }, false),
      screenSrc({ id: 'c1', view_path: '/s/101' }, true),
    ])
      client.setQueryData(['computers', 'c1', 'screen-probe', src], true)
    render(
      <QueryClientProvider client={client}>
        <ComputerScreen computer={node} follow={{ sessionId: 'chat_one' }} />
      </QueryClientProvider>,
    )
    const frame = screen.getByTitle('Screen of Writer')
    expect(frame.getAttribute('src')).not.toContain('view_only')
    expect(screenSrc({ id: 'c1', view_path: '/s/100' }, false)).toContain('view_only=1')
  })
})
