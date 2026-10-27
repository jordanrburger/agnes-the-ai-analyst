import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { AnswerFooter } from './AnswerFooter'
import type { PinCandidate, PinToHome } from './pinHome'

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
        onFeedback={async () => true}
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
    await openPin('Pin to Home')
    expect(pin).toHaveBeenCalledWith(candidate)
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.success.mock.calls[0]?.[0]).toBe('Pinned to Home')
    await openPin('Pinned to Home')
    expect(pin).toHaveBeenCalledTimes(1)
  })

  it('says Already on Home when the pin existed', async () => {
    renderFooter(async () => ({ reused: true }))
    await openPin('Pin to Home')
    await waitFor(() => expect(toastMock.success).toHaveBeenCalled())
    expect(toastMock.success.mock.calls[0]?.[0]).toBe('Already on Home')
  })

  it('explains a failure and stays clickable for a retry', async () => {
    const pin = vi
      .fn<PinToHome>()
      .mockRejectedValueOnce(new ApiError('pin_limit', 409, [], { error: 'pin_limit' }))
      .mockResolvedValueOnce({ reused: false })
    renderFooter(pin)
    await openPin('Pin to Home')
    await waitFor(() => expect(toastMock.warning).toHaveBeenCalled())
    expect(toastMock.warning.mock.calls[0]?.[0]).toBe(
      'Home is full. Remove a tile there to pin another.',
    )
    await openPin('Pin to Home')
    expect(pin).toHaveBeenCalledTimes(2)
  })
})
