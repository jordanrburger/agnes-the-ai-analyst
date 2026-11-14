import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CORRECTION_SENT_MESSAGE, CorrectionDialog, sourcePhrase } from './CorrectionDialog'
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

  it('says where the field comes from', async () => {
    const placed = {
      ...person,
      in_directory: true,
      manager_email: 'boss@test.com',
      title: 'Analyst',
      source: 'hr',
      updated_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
      field_sources: { manager_email: 'hr', title: 'admin' },
    } as unknown as DirectoryPerson
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CorrectionDialog person={placed} open onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(screen.getByText(/Manager comes from the hr import, imported/)).toBeTruthy()
    expect(sourcePhrase('admin')).toBe('an admin edit')
    expect(sourcePhrase('sync:okta')).toBe('the okta sync')
  })
})
