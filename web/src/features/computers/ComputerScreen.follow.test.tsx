import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { ComputerScreen, NO_AGENT_SCREEN } from './ComputerScreen'
import { screenSrc, type Computer } from './model'

const computer = (over: Partial<Computer> = {}): Computer =>
  ({
    id: 'c1',
    name: 'My computer',
    status: 'running',
    ready: true,
    browser: true,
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
    screenSrc(node, false),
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
  it('shows only the screen of the conversation that is watching it', () => {
    expect(shownScreen(computer(), { sessionId: 'chat_two', agentId: 'a1' })).toBe(
      'Screen of Writer',
    )
    expect(screen.queryByRole('radiogroup')).toBeNull()
  })

  it('shows the shared desktop while agents have no browsers of their own', () => {
    expect(shownScreen(computer({ browser: false, screens: [] }), { sessionId: 'chat_two' })).toBe(
      'Screen of My computer',
    )
  })

  it('falls back to the agent’s screen and shows no other screen', () => {
    expect(shownScreen(computer(), { sessionId: 'chat_gone', agentId: 'a1' })).toBe(
      'Screen of Analyst',
    )
    cleanup()
    expect(shownScreen(computer(), { sessionId: 'chat_gone', agentId: 'a9' })).toBeUndefined()
    expect(screen.getByText(NO_AGENT_SCREEN)).toBeTruthy()
    expect(screen.queryByRole('radiogroup')).toBeNull()
  })

  it('keeps the agent’s screen while the owner holds their own', () => {
    expect(shownScreen(computer({ held: true }), { sessionId: 'chat_two' })).toBe(
      'Screen of Writer',
    )
  })

  it('gives the owner input only on the agent’s screen they hold', () => {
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
      screenSrc({ id: 'c1', view_path: '/s/101' }, false),
    ])
      client.setQueryData(['computers', 'c1', 'screen-probe', src], true)
    const view = render(
      <QueryClientProvider client={client}>
        <ComputerScreen computer={node} follow={{ sessionId: 'chat_two' }} />
      </QueryClientProvider>,
    )
    expect(screen.getByTitle('Screen of Writer').getAttribute('src')).toContain('view_only=0')
    view.unmount()
    render(
      <QueryClientProvider client={client}>
        <ComputerScreen computer={node} follow={{ sessionId: 'chat_one' }} />
      </QueryClientProvider>,
    )
    expect(screen.getByTitle('Screen of Analyst').getAttribute('src')).toContain('view_only=1')
  })
})
