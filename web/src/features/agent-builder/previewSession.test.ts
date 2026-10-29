import { describe, expect, it, vi } from 'vitest'
import { sessionStartError } from './previewCopy'
import {
  createPreviewSession,
  PreviewError,
  type PreviewSocketHandlers,
  type PreviewState,
  type PreviewTransport,
} from './previewSession'

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

function harness(overrides: Partial<PreviewTransport> = {}) {
  const sent: unknown[] = []
  const archived: string[] = []
  const handBack: string[] = []
  let handlers: PreviewSocketHandlers | null = null
  let open = false
  let state: PreviewState | null = null
  const transport: PreviewTransport = {
    create: vi.fn(async () => ({ id: 'sess-1', wsUrl: 'ws://one' })),
    ticket: vi.fn(async () => 'ws://again'),
    archive: (id) => archived.push(id),
    connect: (_url, next) => {
      handlers = next
      return {
        send: (data) => sent.push(JSON.parse(data)),
        close: () => {
          open = false
        },
        isOpen: () => open,
      }
    },
    ...overrides,
  }
  const session = createPreviewSession({
    transport,
    resolveSlug: async () => 'helper',
    resolveLabel: 'Saving configuration…',
    sessionKey: () => 'agent-1',
    onHandBack: (text) => handBack.push(text),
    onUpdate: (next) => {
      state = next
    },
    newSubmitId: () => 'submit-1',
  })
  const socket = {
    open: () => {
      open = true
      handlers?.onOpen()
    },
    frame: (frame: object) => handlers?.onMessage(JSON.stringify(frame)),
    close: () => {
      open = false
      handlers?.onClose()
    },
  }
  return { session, transport, socket, sent, archived, handBack, state: () => state }
}

describe('createPreviewSession', () => {
  it('opens a session, sends the message and shows the answer', async () => {
    const h = harness()
    const sending = h.session.send('Hello')
    await flush()
    h.socket.open()
    await expect(sending).resolves.toBe(true)
    expect(h.sent).toEqual([{ type: 'user_msg', text: 'Hello', client_msg_id: 'submit-1' }])
    h.socket.frame({ type: 'token', text: 'Hi' })
    h.socket.frame({ type: 'assistant_message', content: 'Hi there' })
    h.socket.frame({ type: 'done' })
    expect(h.state()?.msgs.map((m) => m.text)).toEqual(['Hello', 'Hi there'])
    expect(h.state()?.phase).toBeNull()
  })

  it('hands a message refused before persist back to the composer', async () => {
    const h = harness()
    const sending = h.session.send('Too much')
    await flush()
    h.socket.open()
    await sending
    h.socket.frame({ type: 'error', kind: 'daily_budget', message: '' })
    expect(h.handBack).toEqual(['Too much'])
    expect(h.state()?.msgs).toEqual([])
    expect(h.state()?.errorKind).toBe('daily_budget')
  })

  it('reports a refused session start and returns the text', async () => {
    const h = harness({
      create: async () => {
        throw new PreviewError('refused', '', 403)
      },
    })
    await expect(h.session.send('Hi')).rejects.toBeInstanceOf(PreviewError)
    expect(h.state()?.error).toBe(sessionStartError(403, {}, 'The preview', false))
    expect(h.handBack).toEqual(['Hi'])
  })

  it('re-tickets the same session after the socket drops', async () => {
    const h = harness()
    const first = h.session.send('One')
    await flush()
    h.socket.open()
    await first
    h.socket.frame({ type: 'done' })
    h.socket.close()
    const second = h.session.send('Two')
    await flush()
    h.socket.open()
    await second
    expect(h.transport.create).toHaveBeenCalledTimes(1)
    expect(h.transport.ticket).toHaveBeenCalledWith('sess-1')
  })

  it('answers a question, retires the card on a lost socket, and archives on restart', async () => {
    const h = harness()
    const sending = h.session.send('Ask me')
    await flush()
    h.socket.open()
    await sending
    h.socket.frame({
      type: 'question_request',
      request_id: 'q1',
      questions: [{ question: 'Which?', options: [{ label: 'A' }, { label: 'B' }] }],
    })
    expect(h.state()?.question?.requestId).toBe('q1')
    h.session.answerQuestion({ 'Which?': 'A' })
    expect(h.sent.at(-1)).toEqual({
      type: 'question_answer',
      request_id: 'q1',
      answers: { 'Which?': 'A' },
    })
    h.socket.frame({ type: 'approval_request', request_id: 'a1', tool: 'Bash', input: {} })
    h.socket.close()
    expect(h.state()?.approval).toBeNull()
    expect(h.state()?.error).not.toBeNull()
    h.session.restart()
    expect(h.archived).toEqual(['sess-1'])
    expect(h.state()?.msgs).toEqual([])
  })

  it('releases a handed-off session without cancelling its turn or archiving it', async () => {
    const h = harness()
    const sending = h.session.send('Keep going')
    await flush()
    h.socket.open()
    await sending
    h.session.release()
    expect(h.sent).toEqual([{ type: 'user_msg', text: 'Keep going', client_msg_id: 'submit-1' }])
    expect(h.archived).toEqual([])
  })
})
