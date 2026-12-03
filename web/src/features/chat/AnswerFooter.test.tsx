import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { AnswerFooter, type SendFeedback } from './AnswerFooter'
import type { SendBadAnswer } from './badAnswer'
import { BubbleActionsProvider, COPY_ONLY_BUBBLES } from './bubbleActions'
import { Transcript, type TranscriptProps } from './Transcript'
import { emptyTranscript } from './model'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'
import { openAgentRunDetails } from './agentPage'
import { usePinAnswer } from './usePinAnswer'

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
}))
vi.mock('../../patterns/toast', () => ({ toast: toastMock }))

const candidate: PinCandidate = { sql: 'select 1 as revenue', title: 'Revenue' }

const PinnableFooter = ({ pin }: { pin: PinToHome }) => {
  const { pinned, pinNow } = usePinAnswer()
  return (
    <AnswerFooter
      copyText=""
      question="how much?"
      turnId="t1"
      onFeedback={async () => undefined}
      answerItems={[
        {
          label: pinned ? PIN_COPY.pinned : PIN_COPY.label,
          onSelect: () => pinNow({ candidate, pin }),
        },
      ]}
    />
  )
}

const renderFooter = (pin: PinToHome) =>
  render(
    <TooltipProvider>
      <PinnableFooter pin={pin} />
    </TooltipProvider>,
  )

const openPin = async (label: string) => {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: label }))
  return user
}

beforeEach(() => {
  Object.values(toastMock).forEach((fn) => fn.mockReset())
})

describe('Pin to Home action', () => {
  it('pins the candidate once, then reads Pinned to Home', async () => {
    const pin = vi.fn<PinToHome>(async () => ({ reused: false }))
    renderFooter(pin)
    await openPin(PIN_COPY.label)
    expect(pin).toHaveBeenCalledWith(candidate)
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.success.mock.calls[0]?.[0]).toBe(PIN_COPY.toast)
    await openPin(PIN_COPY.pinned)
    expect(pin).toHaveBeenCalledTimes(1)
  })

  it('says Already on Home when the pin existed', async () => {
    renderFooter(async () => ({ reused: true }))
    await openPin(PIN_COPY.label)
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.success.mock.calls[0]?.[0]).toBe(PIN_COPY.already)
  })

  it('explains a failure and stays clickable for a retry', async () => {
    const pin = vi
      .fn<PinToHome>()
      .mockRejectedValueOnce(new ApiError('pin_limit', 409, [], { error: 'pin_limit' }))
      .mockResolvedValueOnce({ reused: false })
    renderFooter(pin)
    await openPin(PIN_COPY.label)
    await waitFor(() => expect(toastMock.warning).toHaveBeenCalled())
    expect(toastMock.warning.mock.calls[0]?.[0]).toBe(pinFailureCopy('pin_limit'))
    await openPin(PIN_COPY.label)
    expect(pin).toHaveBeenCalledTimes(2)
  })
})

describe('Bad answer comment', () => {
  it('sends the same comment again after a failed send', async () => {
    const unhandled: unknown[] = []
    const recordUnhandled = (reason: unknown) => unhandled.push(reason)
    process.on('unhandledRejection', recordUnhandled)
    onTestFinished(() => {
      process.off('unhandledRejection', recordUnhandled)
    })
    const sent: (string | undefined)[] = []
    const onFeedback = vi.fn<SendFeedback>(async (_turn, _vote, comment) => {
      sent.push(comment)
      if (sent.length === 2) throw new Error('offline')
    })
    const user = userEvent.setup()
    render(
      <TooltipProvider>
        <AnswerFooter
          copyText=""
          question="how much?"
          turnId="t1"
          onFeedback={onFeedback}
          answerItems={[]}
        />
      </TooltipProvider>,
    )
    await user.click(await screen.findByRole('button', { name: 'Bad answer' }))
    const comment = await screen.findByRole('textbox', { name: 'What was wrong? (optional)' })
    await user.type(comment, 'Wrong quarter{Enter}')
    await waitFor(() => expect(sent).toEqual([undefined, 'Wrong quarter']))
    await waitFor(() => expect(unhandled).toEqual([new Error('offline')]))
    await user.type(comment, '{Enter}')
    await waitFor(() => expect(sent).toEqual([undefined, 'Wrong quarter', 'Wrong quarter']))
  })
})

describe('What was wrong card', () => {
  it('ticks reasons with number keys and sends them with a fix on Enter', async () => {
    const onBadAnswer = vi.fn<SendBadAnswer>(async () => undefined)
    const user = userEvent.setup()
    render(
      <TooltipProvider>
        <AnswerFooter
          copyText=""
          question="how much?"
          turnId="t1"
          onFeedback={async () => undefined}
          answerItems={[]}
          onBadAnswer={onBadAnswer}
          canFix
        />
      </TooltipProvider>,
    )
    await user.click(await screen.findByRole('button', { name: 'Bad answer' }))
    const card = await screen.findByRole('group', { name: 'What was wrong with this answer?' })
    card.focus()
    card.closest<HTMLElement>('[data-quick-card]')!.dataset.quickArmsAt = '0'
    await user.keyboard('135{Enter}')
    await waitFor(() =>
      expect(onBadAnswer).toHaveBeenCalledWith('t1', 'how much?', {
        reasons: ['wrong_number', 'misread_question'],
        comment: '',
        tellAdmins: true,
        fix: true,
      }),
    )
    await waitFor(() =>
      expect(screen.queryByRole('group', { name: 'What was wrong with this answer?' })).toBeNull(),
    )
  })
})

describe('Copy message', () => {
  const renderCopy = () =>
    render(
      <TooltipProvider>
        <AnswerFooter
          copyText="Revenue was 42."
          question="how much?"
          turnId="t1"
          onFeedback={async () => undefined}
          answerItems={[]}
        />
      </TooltipProvider>,
    )

  it('says Answer copied only once the copy succeeded', async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    renderCopy()
    await user.click(await screen.findByRole('button', { name: /copy/i }))
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.warning).not.toHaveBeenCalled()
  })

  it('says the browser blocked the clipboard when the copy failed', async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
    renderCopy()
    await user.click(await screen.findByRole('button', { name: /copy/i }))
    await waitFor(() => expect(toastMock.error).toHaveBeenCalled())
    expect(toastMock.success).not.toHaveBeenCalled()
  })
})

describe('scheduled result actions', () => {
  it.each([
    { scheduled: true, standalone: false, bubbles: false },
    { scheduled: true, standalone: true, bubbles: false },
    { scheduled: true, standalone: false, bubbles: true },
    { scheduled: true, standalone: false, bubbles: true, card: 'headline' as const },
    { scheduled: true, standalone: false, bubbles: true, card: 'view' as const },
    { scheduled: false, standalone: false, bubbles: false },
    { scheduled: false, standalone: false, bubbles: true },
  ])(
    'offers Run details only on a scheduled result, bound to its run ($scheduled, $standalone, $bubbles, $card)',
    async ({
      scheduled,
      standalone,
      bubbles,
      card,
    }: {
      scheduled: boolean
      standalone: boolean
      bubbles: boolean
      card?: 'headline' | 'view'
    }) => {
      const user = userEvent.setup()
      const question = 'How many invoices are overdue?'
      const assign = vi.fn()
      if (standalone) {
        vi.stubGlobal('location', { ...window.location, assign })
        onTestFinished(() => {
          vi.unstubAllGlobals()
        })
      }
      const onRunDetails = vi.fn((runId: string) => {
        if (standalone) openAgentRunDetails(null, 'agent-1', runId, true)
      })
      const headline = 'The scheduled revenue total is 400 USD.'
      const answer =
        card === 'view'
          ? '```agnes-view\n{"blocks":[{"type":"note","text":"Revenue is up."}]}\n```'
          : headline
      const client = {} as TranscriptProps['notes']['client']
      render(
        <TooltipProvider>
          <BubbleActionsProvider value={bubbles ? COPY_ONLY_BUBBLES : null}>
            <Transcript
              chatKey="chat-1"
              state={{
                ...emptyTranscript,
                items: [
                  {
                    kind: 'message',
                    message: {
                      id: 'question',
                      role: 'user',
                      parts: [{ type: 'text', text: question }],
                    },
                  },
                  {
                    kind: 'message',
                    message: {
                      id: 'answer',
                      persistedId: 'answer',
                      role: 'assistant',
                      turnId: 't1',
                      producerRunId: scheduled ? 'run_1' : undefined,
                      parts: [{ type: 'text', text: answer }],
                    },
                  },
                ],
              }}
              identity={{ seed: 'agent-1', isDefault: false, name: 'Agnes' }}
              viewer={{ name: 'Person', email: 'person@example.test' }}
              topNotice={null}
              revalidating={false}
              hasOlder={false}
              onOlder={vi.fn()}
              onRetry={vi.fn()}
              onDiscard={vi.fn()}
              onContinue={null}
              onFeedback={async () => {}}
              onAskAgain={null}
              onRunDetails={onRunDetails}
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
          </BubbleActionsProvider>
        </TooltipProvider>,
      )
      if (scheduled) {
        expect(document.querySelector('[data-run-ids]')).toHaveAttribute('data-run-ids', 'run_1')
        if (bubbles) {
          await user.click(
            within(document.querySelector<HTMLElement>('[data-answer]')!).getByRole('button', {
              name: 'More actions',
            }),
          )
          await user.click(await screen.findByRole('menuitem', { name: 'Run details' }))
        } else {
          await user.click(screen.getByRole('button', { name: 'Run details' }))
        }
        expect(onRunDetails).toHaveBeenCalledWith('run_1')
        if (standalone) expect(assign).toHaveBeenCalledWith('/agents?open=agent-1&run=run_1')
      } else {
        expect(screen.queryByRole('button', { name: 'Run details' })).toBeNull()
        if (bubbles) {
          await user.click(
            within(document.querySelector<HTMLElement>('[data-answer]')!).getByRole('button', {
              name: 'More actions',
            }),
          )
          expect(await screen.findByRole('menuitem', { name: 'Copy' })).toBeInTheDocument()
          expect(screen.queryByRole('menuitem', { name: 'Run details' })).toBeNull()
        }
      }
    },
  )
  it('offers Continue from here (new topic) on a finished answer, bound to its turn', async () => {
    const user = userEvent.setup()
    const onContinueTopic = vi.fn()
    const client = {} as TranscriptProps['notes']['client']
    render(
      <TooltipProvider>
        <BubbleActionsProvider value={null}>
          <Transcript
            chatKey="chat-1"
            state={{
              ...emptyTranscript,
              items: [
                {
                  kind: 'message',
                  message: { id: 'q', role: 'user', parts: [{ type: 'text', text: 'Why?' }] },
                },
                {
                  kind: 'message',
                  message: {
                    id: 'a',
                    persistedId: 'a',
                    role: 'assistant',
                    turnId: 't1',
                    parts: [{ type: 'text', text: 'Because.' }],
                  },
                },
              ],
            }}
            identity={{ seed: 'agent-1', isDefault: false, name: 'Agnes' }}
            viewer={{ name: 'Person', email: 'person@example.test' }}
            topNotice={null}
            revalidating={false}
            hasOlder={false}
            onOlder={vi.fn()}
            onRetry={vi.fn()}
            onDiscard={vi.fn()}
            onContinue={null}
            onFeedback={async () => {}}
            onAskAgain={null}
            onContinueTopic={onContinueTopic}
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
        </BubbleActionsProvider>
      </TooltipProvider>,
    )
    await user.click(screen.getByRole('button', { name: 'Continue from here (new topic)' }))
    expect(onContinueTopic).toHaveBeenCalledWith('t1')
  })
})
