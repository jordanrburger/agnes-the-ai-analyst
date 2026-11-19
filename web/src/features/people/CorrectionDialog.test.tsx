import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CORRECTION_SENT_MESSAGE, CorrectionDialog } from './CorrectionDialog'
import { peopleApi } from './api'
import type { DirectoryPerson } from './model'

const person = { name: 'Ada', email: 'ada@test.com', user_id: 'u1' } as unknown as DirectoryPerson

describe('CorrectionDialog', () => {
  it('confirms in the dialog that the report was sent, whatever the toast switch says', async () => {
    vi.spyOn(peopleApi, 'reportCorrection').mockResolvedValue({} as never)
    const onClose = vi.fn()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CorrectionDialog person={person} open onClose={onClose} />
      </QueryClientProvider>,
    )
    await userEvent.type(screen.getByLabelText('What it should be'), 'boss@test.com')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByText(CORRECTION_SENT_MESSAGE)).toBeTruthy())
    expect(onClose).not.toHaveBeenCalled()
    await userEvent.click(screen.getAllByRole('button', { name: 'Close' }).at(-1)!)
    expect(onClose).toHaveBeenCalled()
  })
})
