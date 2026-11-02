import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { FormSection } from '../../patterns/FormPage'
import { ReaderSettingsForm } from './ReaderSettingsForm'

const section = (onSubmit: FormSection['onSubmit']): FormSection => ({
  id: 'readers',
  title: 'Reader experience',
  fields: [{ kind: 'select', name: 'presentation', label: 'Presentation', options: [] }],
  values: { presentation: 'off' },
  revision: '1',
  submitLabel: 'Save reader experience',
  onSubmit,
})

describe('ReaderSettingsForm', () => {
  it('saves a changed calendar date instead of the previous input value', async () => {
    const user = userEvent.setup()
    const save = vi.fn().mockResolvedValue(undefined)
    render(
      <ReaderSettingsForm
        section={{
          ...section(save),
          fields: [{ kind: 'text', type: 'date', name: 'expires_at', label: 'Valid until' }],
          values: { expires_at: '2026-10-25' },
        }}
        onDirtyChange={vi.fn()}
      />,
    )
    fireEvent.change(screen.getByLabelText('Valid until'), { target: { value: '2027-01-01' } })
    await user.click(screen.getByRole('button', { name: 'Save reader experience' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ expires_at: '2027-01-01' }))
  })
  it('keeps the last successful opening mode when a later edit is cancelled', async () => {
    const user = userEvent.setup()
    const save = vi.fn().mockResolvedValue(undefined)
    render(<ReaderSettingsForm section={section(save)} menuItems={[]} onDirtyChange={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Document, with presentation available/ }))
    await user.click(screen.getByRole('button', { name: 'Save reader experience' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ presentation: 'available' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save reader experience' })).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    await user.click(screen.getByRole('radio', { name: /Presentation first/ }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(
      screen.getByRole('radio', { name: /Document, with presentation available/ }),
    ).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('button', { name: 'Save reader experience' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('retains a failed save for an explicit retry', async () => {
    const user = userEvent.setup()
    const save = vi
      .fn()
      .mockRejectedValueOnce(new Error('Service unavailable'))
      .mockResolvedValue(undefined)
    const dirty = vi.fn()
    render(<ReaderSettingsForm section={section(save)} menuItems={[]} onDirtyChange={dirty} />)
    await user.click(screen.getByRole('radio', { name: /Presentation first/ }))
    await user.click(screen.getByRole('button', { name: 'Save reader experience' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your changes are still here')
    expect(screen.getByRole('radio', { name: /Presentation first/ })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(dirty).toHaveBeenLastCalledWith(true)
    await user.click(screen.getByRole('button', { name: 'Save reader experience' }))
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save reader experience' })).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    expect(save).toHaveBeenLastCalledWith({ presentation: 'start' })
  })
})
