import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { AssistantMessageFrame, ServerFrame } from '../../api/chatFrames'
import { chatApi } from './api'
import { EMPTY_TAKEN } from './attachments'
import { createJourneys } from './journeys'
import { emptyTranscript, type HistoryMessage, type TranscriptState } from './model'
import type { OpenSocket } from './stream'
import { Transcript } from './Transcript'
import { transcriptReducer } from './transcriptReducer'
import { useChatSession } from './useChatSession'

const api = createApiClient('csrf', 'http://localhost')
const client = chatApi(api)
const interrupted =
  'Tool interrupted before a completion result was received; effects may have occurred.'
const parts: NonNullable<AssistantMessageFrame['parts']> = [
  { type: 'text', text: 'Starting the foreground command.' },
  {
    type: 'tool',
    tool_use_id: 'stopped-tool',
    tool: 'Bash',
    args: { command: 'sleep 60' },
    state: 'output-error',
    result: interrupted,
    is_error: true,
  },
]
const stopped: HistoryMessage = {
  id: 'stopped-message',
  role: 'assistant',
  content: 'Starting the foreground command.',
  turn_id: 'stopped-turn',
  tool_calls: [
    { interrupted: true, reason: 'stopped_by_user' },
    { tool: 'Bash', args: { command: 'sleep 60' } },
  ],
  parts,
}
const realFailure: HistoryMessage = {
  id: 'failed-message',
  role: 'assistant',
  content: '',
  turn_id: 'failed-turn',
  tool_calls: [{ interrupted: true, reason: 'stopped_by_user' }],
  parts: [
    {
      type: 'tool',
      tool_use_id: 'failed-tool',
      tool: 'Bash',
      args: { command: 'exit 1' },
      state: 'output-error',
      result: 'Command failed with exit code 1.',
      is_error: true,
    },
  ],
}
const history = [realFailure, stopped]

const transcript = (state: TranscriptState) => (
  <TooltipProvider>
    <Transcript
      chatKey="chat-1"
      state={state}
      identity={{ seed: 'agent-1', isDefault: false, name: 'Agnes' }}
      viewer={{ name: 'Person', email: 'person@example.com' }}
      topNotice={null}
      revalidating={false}
      hasOlder={false}
      onOlder={vi.fn()}
      onRetry={vi.fn()}
      onDiscard={vi.fn()}
      onContinue={null}
      onFeedback={async () => {}}
      onAskAgain={null}
      decisionHandlers={{
        brand: 'Agnes',
        client,
        memory: false,
        onApproval: vi.fn(),
        onAnswer: vi.fn(),
        onDismiss: vi.fn(),
      }}
      notes={{ client, chatId: 'chat-1', agentId: 'agent-1' }}
      suggest={null}
      artifactCards={null}
      fileChips={null}
      citations={null}
      paneErrored={new Set()}
    />
  </TooltipProvider>
)
const frame = (state: TranscriptState, value: ServerFrame) =>
  transcriptReducer(state, { type: 'frame', frame: value, brand: 'Agnes', now: 1000 })

const verifyStoppedAndRealFailure = async (inline = false) => {
  if (inline) {
    expect(screen.getByText(/Worked through.*1 stopped$/)).toBeInTheDocument()
    expect(screen.queryByText(interrupted)).toBeNull()
    expect(screen.getByText(/Worked through.*1 didn.t work$/)).toBeInTheDocument()
    expect(screen.getByText('This answer was stopped.')).toBeInTheDocument()
    expect(screen.getByText(/These steps didn.t work/)).toBeInTheDocument()
    return
  }
  const group = await screen.findByRole('group', { name: /Steps: Ran a command.*Stopped/ })
  const toggle = within(group).getByRole('button', { name: /Stopped/ })
  expect(toggle).not.toHaveAccessibleName(/failed|not run/i)
  expect(within(group.parentElement!).queryByText(/steps didn.t work/)).toBeNull()
  expect(screen.getByText('This answer was stopped.')).toBeInTheDocument()
  const failedGroup = screen.getByRole('group', { name: 'Steps: Ran a command' })
  expect(within(failedGroup).getByRole('button', { name: /failed/ })).toBeInTheDocument()
  expect(
    within(failedGroup.parentElement!).getByText(/These steps didn.t work/),
  ).toBeInTheDocument()
  const user = userEvent.setup()
  await user.click(toggle)
  await user.click(within(group).getByRole('button', { name: 'Details' }))
  expect(within(group).getByText(interrupted)).toBeInTheDocument()
  expect(within(group).queryByText(/not run|failed/i)).toBeNull()
}

beforeEach(() => {
  document.documentElement.dataset.look = 'next'
})
afterEach(() => {
  delete document.documentElement.dataset.look
  document.getElementById('agnes-bootstrap')?.remove()
  vi.unstubAllGlobals()
})

it.each([false, true])(
  'renders only a verified correlated stopped tool neutrally after live termination proof (inline=%s)',
  async (inline) => {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { inline_agent_output: inline } })
    document.head.append(bootstrap)
    let state = transcriptReducer(emptyTranscript, {
      type: 'history',
      brand: 'Agnes',
      messages: [realFailure],
    })
    state = frame(state, {
      type: 'token',
      turn_id: 'stopped-turn',
      text: 'Starting the foreground command.',
    })
    state = frame(state, {
      type: 'tool_call',
      turn_id: 'stopped-turn',
      tool_use_id: 'stopped-tool',
      tool: 'Bash',
      args: { command: 'sleep 60' },
    })
    state = frame(state, {
      type: 'tool_result',
      turn_id: 'stopped-turn',
      tool_use_id: 'stopped-tool',
      tool: 'Bash',
      result: interrupted,
      is_error: true,
    })
    state = frame(state, {
      type: 'assistant_message',
      turn_id: 'stopped-turn',
      content: 'Starting the foreground command.',
      parts,
      interrupted_reason: 'stopped_by_user',
    })
    state = frame(state, {
      type: 'turn_state',
      turn_id: 'stopped-turn',
      outcome: 'stopped',
      exec_state: 'ended',
      evidence: 'unverified',
      stop: 'requested',
    })
    const shown = render(transcript(state))
    expect(screen.queryByText('This answer was stopped.')).toBeNull()
    state = frame(state, {
      type: 'turn_state',
      turn_id: 'failed-turn',
      outcome: 'stopped',
      exec_state: 'ended',
      evidence: 'verified',
      stop: 'confirmed',
    })
    shown.rerender(transcript(state))
    expect(screen.queryByText('This answer was stopped.')).toBeNull()
    state = frame(state, {
      type: 'turn_state',
      turn_id: 'stopped-turn',
      evidence: 'verified',
      stop: 'confirmed',
    })
    shown.rerender(transcript(state))
    await verifyStoppedAndRealFailure(inline)
  },
)

it('uses the existing ticket proof for the loaded stopped turn on reload', async () => {
  let releaseTicket: () => void = () => {
    throw new Error('ticket was not requested')
  }
  const reloadHistory: HistoryMessage[] = [
    ...history,
    {
      id: 'queued-question',
      role: 'user',
      content: 'Queued question that must not execute',
      turn_id: 'queued-turn',
    },
    { id: 'later-question', role: 'user', content: 'Continue normally', turn_id: 'later-turn' },
    {
      id: 'later-answer',
      role: 'assistant',
      content: 'Later completed answer',
      turn_id: 'later-turn',
    },
  ]
  let current = emptyTranscript
  let requested = ''
  let ticketRequested = false
  const response = (value: unknown) =>
    new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const path = new URL(request.url).pathname
    if (path.endsWith('/messages')) return response(reloadHistory)
    if (path.endsWith('/ticket')) {
      requested = request.headers.get('X-Turn-Ids') ?? ''
      ticketRequested = true
      return new Promise<Response>((resolve) => {
        releaseTicket = () =>
          resolve(
            response({
              ws_url: 'ws://localhost/chat',
              turn_in_flight: false,
              turn_status: {
                state: 'idle',
                turns: ['stopped-turn', 'queued-turn']
                  .filter((id) => requested.split(',').includes(id))
                  .map((id, index) => ({
                    turn_id: id,
                    seq: index + 1,
                    state: 'stopped',
                    exec_state: 'ended',
                    evidence: 'verified',
                    stop: 'confirmed',
                  })),
              },
            }),
          )
      })
    }
    if (path.endsWith('/status')) return response({ state: 'idle', turns: [] })
    throw new Error(`Unexpected request: ${request.method} ${path}`)
  })
  const sessionApi = createApiClient('csrf', 'http://localhost')
  const openSocket: OpenSocket = () => ({ isOpen: () => true, send: vi.fn(), close: vi.fn() })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const journeys = createJourneys(async () => 200, false)
  const Conversation = () => {
    const session = useChatSession({
      api: sessionApi,
      chatId: 'chat-1',
      brand: 'Agnes',
      viewerEmail: 'person@example.com',
      newestFirst: false,
      embeddedAgent: null,
      journeys,
      onCreated: vi.fn(),
      onLeave: vi.fn(),
      onRestoreDraft: vi.fn(),
      onResubmitted: vi.fn(),
      draftText: () => '',
      composerAttachments: () => EMPTY_TAKEN,
      onRestoreAttachments: vi.fn(),
      memoryOff: () => false,
      pickedAgent: () => null,
      onAgentRefused: vi.fn(),
      onRestoreContext: vi.fn(),
      openSocket,
    })
    current = session.state
    return transcript(session.state)
  }
  const shown = render(
    <QueryClientProvider client={queryClient}>
      <Conversation />
    </QueryClientProvider>,
  )
  await screen.findByText('This answer was interrupted before it finished.')
  expect(screen.queryByText('This answer was stopped.')).toBeNull()
  await waitFor(() => expect(ticketRequested).toBe(true))
  await act(async () => {
    releaseTicket()
  })
  await verifyStoppedAndRealFailure()
  expect(requested.split(',')).toContain('stopped-turn')
  expect(requested.split(',')).toContain('queued-turn')
  expect(requested.split(',')).not.toContain('later-turn')
  const queued = screen.getByText('Queued question that must not execute').parentElement!
  expect(within(queued).getByText('Stopped')).toBeInTheDocument()
  expect(screen.getByText('Later completed answer')).toBeInTheDocument()
  expect(
    current.items.some(
      (item) =>
        item.kind === 'message' &&
        item.message.role === 'assistant' &&
        item.message.turnId === 'queued-turn',
    ),
  ).toBe(false)
  shown.unmount()
  queryClient.clear()
})
