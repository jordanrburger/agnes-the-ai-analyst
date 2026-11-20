import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ChatLanding } from './ChatLanding'
import type { LandingView } from './useLanding'

const VIEW: LandingView = {
  greeting: { text: 'Good morning, Dana', night: false },
  description: 'Answers from your data.',
  reach: { kind: 'none' },
  composerNote: null,
  skills: { names: [], more: 0 },
  trust: null,
  setup: null,
  lede: null,
  offerTools: false,
  starters: null,
  loading: false,
  failed: false,
  placeholder: null,
}

const mount = (view: LandingView, recent: string | null = null) =>
  render(
    <ChatLanding
      view={view}
      agentId={null}
      picker={null}
      composer={<textarea aria-label="Ask" />}
      starters={null}
      recent={recent ? <p>{recent}</p> : null}
    />,
  )

describe('new chat start', () => {
  it('opens with the same greeting heading as Home and no agent introduction', () => {
    mount(VIEW, 'Recent chats')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Good morning, Dana')
    expect(screen.queryByText('Answers from your data.')).toBeNull()
    expect(screen.getByRole('textbox', { name: 'Ask' })).toBeInTheDocument()
    expect(screen.getByText('Recent chats')).toBeInTheDocument()
  })

  it('keeps the greeting and recent chats on an empty instance and offers setup under the composer', () => {
    mount(
      {
        ...VIEW,
        setup: {
          heading: 'Set up Acme for your team',
          lede: 'Nothing is connected yet.',
          action: { label: 'Add your first data', href: '/admin/data-sources?add=1' },
        },
      },
      'Recent chats',
    )
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Good morning, Dana')
    expect(screen.getByText('Set up Acme for your team')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Add your first data' })).toBeInTheDocument()
    expect(screen.getByText('Recent chats')).toBeInTheDocument()
  })
})
