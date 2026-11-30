import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { AnswerFooter, type SendFeedback } from './AnswerFooter'
import type { SendBadAnswer } from './badAnswer'
import { Transcript, type TranscriptProps } from './Transcript'
import { emptyTranscript } from './model'
import { NEW_ARTIFACT_DRAFT_KEY } from '../artifacts-filters/newArtifactApi'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'
import { openAgentRunDetails } from './agentPage'

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
}))
vi.mock('../../patterns/toast', () => ({ toast: toastMock }))

const candidate: PinCandidate = { sql: 'select 1 as revenue', title: 'Revenue' }

const renderFooter = (pin: PinToHome) =>
  render(
    <TooltipProvider>
      <AnswerFooter
        copyText=""
        question="how much?"
        turnId="t1"
        onFeedback={async () => undefined}
        onAskAgain={undefined}
        pinToHome={{ candidate, pin }}
      />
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
          onAskAgain={undefined}
          pinToHome={undefined}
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
          onAskAgain={undefined}
          pinToHome={undefined}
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
          onAskAgain={undefined}
          pinToHome={undefined}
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
    { scheduled: true, standalone: false, question: 'How many invoices are overdue?' },
    { scheduled: true, standalone: true, question: 'How many invoices are overdue?' },
    { scheduled: false, standalone: false, question: 'How many invoices are overdue?' },
    { scheduled: false, standalone: false, question: '' },
  ])(
    'keeps toolbar actions bound to their answer ($scheduled, $standalone, $question)',
    async ({ scheduled, standalone, question }) => {
      const user = userEvent.setup()
      const onAskAgain = vi.fn()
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
      const answer = 'The scheduled revenue total is 400 USD.'
      const client = {} as TranscriptProps['notes']['client']
      const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
      vi.spyOn(window, 'open').mockReturnValue(null)
      localStorage.removeItem(NEW_ARTIFACT_DRAFT_KEY)
      render(
        <TooltipProvider>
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
            onAskAgain={onAskAgain}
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
        </TooltipProvider>,
      )
      if (scheduled) {
        expect(screen.getByText(answer).closest('[data-run-ids]')).toHaveAttribute(
          'data-run-ids',
          'run_1',
        )
        expect(screen.queryByRole('button', { name: 'Ask the same question again' })).toBeNull()
        expect(screen.queryByRole('button', { name: 'Make it an agent' })).toBeNull()
        await user.click(screen.getByRole('button', { name: 'Run details' }))
        expect(onRunDetails).toHaveBeenCalledWith('run_1')
        if (standalone) expect(assign).toHaveBeenCalledWith('/agents?open=agent-1&run=run_1')
      } else {
        expect(screen.queryByRole('button', { name: 'Run details' })).toBeNull()
        await user.click(screen.getByRole('button', { name: 'Ask the same question again' }))
        expect(onAskAgain).toHaveBeenCalledTimes(1)
        expect(screen.getByRole('button', { name: 'Make it an agent' })).toBeInTheDocument()
      }
      await user.click(screen.getByRole('button', { name: /copy/i }))
      expect(writeText).toHaveBeenCalledWith(answer)
      await user.click(screen.getByRole('button', { name: 'Save as artifact' }))
      expect(JSON.parse(localStorage.getItem(NEW_ARTIFACT_DRAFT_KEY) ?? '{}')).toMatchObject({
        title: scheduled ? '' : question,
        markdown: answer,
      })
      if (scheduled) expect(onAskAgain).not.toHaveBeenCalled()
    },
  )
})

describe('Continue from here', () => {
  const renderContinue = (onContinueTopic?: () => void) =>
    render(
      <TooltipProvider>
        <AnswerFooter
          copyText=""
          question="why?"
          turnId="t1"
          onFeedback={async () => undefined}
          onAskAgain={undefined}
          pinToHome={undefined}
          onContinueTopic={onContinueTopic}
        />
      </TooltipProvider>,
    )

  it('offers Continue from here (new topic) only in an agent conversation', async () => {
    const onContinueTopic = vi.fn()
    renderContinue(onContinueTopic)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Continue from here (new topic)' }))
    expect(onContinueTopic).toHaveBeenCalledTimes(1)
  })

  it('is absent without a handler', () => {
    renderContinue(undefined)
    expect(screen.queryByRole('button', { name: 'Continue from here (new topic)' })).toBeNull()
  })
})
