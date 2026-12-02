import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ChatApi } from '../chat/api'
import { emptyTranscript, type DecisionCard } from '../chat/model'
import type { TranscriptProps } from '../chat/Transcript'
import type { ChatSession } from '../chat/useChatSession'
import { AppAskThread } from './AppAskThread'

const seen: { props: TranscriptProps | null } = { props: null }

vi.mock('../chat/Transcript', () => ({
  Transcript: (props: TranscriptProps) => {
    seen.props = props
    return <div>transcript</div>
  },
}))

vi.mock('../chat/DecisionView', () => ({
  DecisionView: ({ card }: { card: { requestId: string } }) => (
    <div>{`card ${card.requestId}`}</div>
  ),
}))

const session = (decisions: Record<string, DecisionCard> = {}) =>
  ({
    state: { ...emptyTranscript, decisions },
    send: vi.fn(),
    askAgain: vi.fn(),
  }) as unknown as ChatSession

const base = {
  client: {} as ChatApi,
  onCardSend: vi.fn(),
  chatId: 'c1',
  brand: 'Agnes',
  responder: 'Agnes',
  agentId: null,
  viewer: { name: 'Dana', email: 'dana@example.com' },
  onPick: vi.fn(),
  onAskAgain: vi.fn(),
  empty: { about: 'Finance Overview — Control Room', starters: ['What needs my attention today?'] },
}

describe('AppAskThread', () => {
  it('draws the full chat transcript and sends picked actions through the app', () => {
    const onSend = vi.fn()
    const chat = session()
    render(<AppAskThread {...base} session={chat} onSend={onSend} unavailable={null} />)
    const props = seen.props!
    props.suggest?.onSendAction?.('Break it down by entity', null)
    props.suggest?.onResend?.('Compare to budget')
    expect(onSend).toHaveBeenNthCalledWith(1, 'Break it down by entity')
    expect(onSend).toHaveBeenNthCalledWith(2, 'Compare to budget')
    expect(chat.send).not.toHaveBeenCalled()
    expect(props.suggest?.disabled).toBe(false)
    expect(props.onAskAgain).toBe(base.onAskAgain)
  })

  it('keeps suggestions and Ask again off while Ask is unavailable, and says why', () => {
    const reason = 'Allow agents to read this app in the app settings first.'
    render(<AppAskThread {...base} session={session()} onSend={vi.fn()} unavailable={reason} />)
    expect(seen.props?.suggest).toMatchObject({ disabled: true, disabledReason: reason })
    expect(seen.props?.onAskAgain).toBeNull()
    expect(seen.props?.onAskAgainMessage).toBeNull()
  })

  it('shows a waiting decision above the composer, as the full chat does', () => {
    const card = { requestId: 'r1', decision: null } as unknown as DecisionCard
    const done = { requestId: 'r2', decision: 'approve' } as unknown as DecisionCard
    render(
      <AppAskThread
        {...base}
        session={session({ r1: card, r2: done })}
        onSend={vi.fn()}
        unavailable={null}
      />,
    )
    expect(screen.getByText('card r1')).toBeInTheDocument()
    expect(screen.queryByText('card r2')).toBeNull()
  })

  it('starts an empty conversation with what Agnes can see and three ways in', async () => {
    const onSend = vi.fn()
    render(
      <AppAskThread
        {...base}
        chatId={null}
        session={session()}
        onSend={onSend}
        unavailable={null}
      />,
    )
    expect(screen.getByText('Agnes can see Finance Overview — Control Room.')).toBeInTheDocument()
    screen.getByRole('button', { name: 'What needs my attention today?' }).click()
    expect(onSend).toHaveBeenCalledWith('What needs my attention today?')
  })
})
