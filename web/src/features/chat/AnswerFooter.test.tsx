import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { AnswerFooter, type SendFeedback } from './AnswerFooter'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'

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

  it('says Message copied only once the copy succeeded', async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    renderCopy()
    await user.click(await screen.findByRole('button', { name: /copy/i }))
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.warning).not.toHaveBeenCalled()
  })

  it("says Couldn't copy to clipboard when the copy failed", async () => {
    const user = userEvent.setup()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
    renderCopy()
    await user.click(await screen.findByRole('button', { name: /copy/i }))
    await waitFor(() => expect(toastMock.warning).toHaveBeenCalled())
    expect(toastMock.success).not.toHaveBeenCalled()
  })
})
