import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ChatApi } from '../chat/api'
import type { ChatSession } from '../chat/useChatSession'
import type { AskChat } from './askHistory'
import { AskSheet, conversationMenu } from './AskSheet'

vi.mock('./AppAskThread', () => ({ AppAskThread: () => <div>thread</div> }))

const sheet = (chatId: string | null, chats: AskChat[] = []) => ({
  brand: 'Agnes',
  title: chatId ? 'Why is net margin down?' : 'New conversation',
  responder: 'Agnes',
  viewer: { name: 'Dana', email: 'dana@example.com' },
  session: {} as ChatSession,
  client: {} as ChatApi,
  chatId,
  agentId: null,
  chats,
  moreInChats: false,
  onSelect: vi.fn(),
  onArchive: vi.fn(),
  onNew: vi.fn(),
  onClose: vi.fn(),
  placements: {
    current: 'bottom' as const,
    canDockRight: false,
    rightReason: 'Needs a wider window',
    onPlace: vi.fn(),
  },
  onPick: vi.fn(),
  onSend: vi.fn(),
  onCardSend: vi.fn(),
  onAskAgain: null,
  unavailable: null,
  share: 45,
  empty: { about: 'Finance Overview', starters: [] },
  footer: <div>composer</div>,
})

describe('AskSheet', () => {
  it('keeps the header to the conversation, New, More and Hide', async () => {
    const props = sheet('c1', [{ id: 'c1', title: 'Why is net margin down?' }])
    render(<AskSheet {...props} />)
    expect(
      screen.getByRole('button', { name: 'Why is net margin down?, switch conversation' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New conversation' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Hide' }))
    expect(props.onClose).toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Conversation options' }))
    expect(await screen.findByRole('menuitem', { name: /Open in full chat/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Pop out as a window/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('menuitem', { name: /Archive this conversation/ }))
    expect(props.onArchive).toHaveBeenCalledWith({ id: 'c1', title: 'Why is net margin down?' })
  })

  it('says why the right side is not offered on a narrow window', async () => {
    render(<AskSheet {...sheet('c1')} />)
    await userEvent.click(screen.getByRole('button', { name: 'Conversation options' }))
    const right = await screen.findByRole('menuitem', { name: /Move to right side/ })
    expect(right).toHaveAttribute('aria-disabled', 'true')
    expect(right).toHaveTextContent('Needs a wider window')
  })

  it('offers no New, full chat or archive before the first question', async () => {
    render(<AskSheet {...sheet(null)} />)
    expect(screen.queryByRole('button', { name: 'New conversation' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Conversation options' }))
    expect(await screen.findByRole('menuitem', { name: /Pop out as a window/ })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /Open in full chat/ })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: /Archive/ })).toBeNull()
  })

  it('has a way back to the app when it fills a phone screen', async () => {
    const props = { ...sheet('c1'), placements: null }
    render(<AskSheet {...props} backTo="Finance Overview" />)
    expect(screen.queryByRole('button', { name: 'Hide' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Back to Finance Overview' }))
    expect(props.onClose).toHaveBeenCalled()
  })

  it('hides on Esc, but the first Esc in a half-typed message only leaves the box', async () => {
    const props = sheet('c1')
    render(<AskSheet {...props} footer={<textarea aria-label="Message" />} />)
    const box = screen.getByRole('textbox', { name: 'Message' })
    await userEvent.type(box, 'half a question')
    await userEvent.keyboard('{Escape}')
    expect(props.onClose).not.toHaveBeenCalled()
    expect(box).not.toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(props.onClose).toHaveBeenCalled()
  })
})

describe('conversationMenu', () => {
  const now = new Date('2026-11-27T12:00:00Z')
  const chats: AskChat[] = [
    { id: 'a', title: 'Why is net margin down?', when: '2026-11-27T10:00:00Z' },
    { id: 'b', title: 'What changed this week?', agentId: 'close', when: '2026-11-26T12:00:00Z' },
  ]

  it('shows even a single conversation, with a way to start a new one', () => {
    const onNew = vi.fn()
    const items = conversationMenu({
      chats: chats.slice(0, 1),
      chatId: 'a',
      moreInChats: false,
      onSelect: vi.fn(),
      onNew,
      now,
    })
    expect(items.map((item) => item.label)).toEqual(['Why is net margin down?', 'New conversation'])
    items[1]?.onSelect?.()
    expect(onNew).toHaveBeenCalled()
  })

  it('offers New conversation before the first question', () => {
    const items = conversationMenu({
      chats: [],
      chatId: null,
      moreInChats: false,
      onSelect: vi.fn(),
      onNew: vi.fn(),
      now,
    })
    expect(items.map((item) => item.label)).toEqual(['New conversation'])
  })

  it('lists recent conversations with when, and switches', () => {
    const onSelect = vi.fn()
    const items = conversationMenu({
      chats,
      chatId: 'a',
      moreInChats: true,
      onSelect,
      onNew: vi.fn(),
      now,
    })
    expect(items.map((item) => item.label)).toEqual([
      'Why is net margin down?',
      'What changed this week?',
      'New conversation',
      'Older conversations are in Chats',
    ])
    expect(items[0]?.heading).toBe('Recent in this app')
    expect(items[0]?.description).toBeTruthy()
    items[1]?.onSelect?.()
    expect(onSelect).toHaveBeenCalledWith('b', 'close')
  })
})
