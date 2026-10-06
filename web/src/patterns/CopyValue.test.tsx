import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CopyValue } from './CopyValue'

afterEach(() => {
  vi.unstubAllGlobals()
})

function stubClipboard(writeText: (value: string) => Promise<void>) {
  vi.stubGlobal('navigator', { ...window.navigator, clipboard: { writeText } })
}

describe('CopyValue', () => {
  it('renders without a TooltipProvider and labels the read-only value', () => {
    render(<CopyValue id="cv" label="Redirect URL" value="https://example.com/cb" />)
    const input = screen.getByLabelText('Redirect URL')
    expect(input).toHaveValue('https://example.com/cb')
    expect(input).toHaveAttribute('readonly')
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })

  it('copies the value and confirms it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue id="cv" label="Redirect URL" value="https://example.com/cb" />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(writeText).toHaveBeenCalledWith('https://example.com/cb')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('drops the confirmation once the value changes', async () => {
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    const { rerender } = render(
      <CopyValue id="cv" label="Redirect URL" value="https://a.example/cb" />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    rerender(<CopyValue id="cv" label="Redirect URL" value="https://b.example/cb" />)
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })

  it('does not let a late copy of an older value confirm a newer one', async () => {
    const pending: Array<() => void> = []
    stubClipboard(() => new Promise<void>((resolve) => pending.push(resolve)))
    const { rerender } = render(
      <CopyValue id="cv" label="Redirect URL" value="https://a.example/cb" />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    rerender(<CopyValue id="cv" label="Redirect URL" value="https://b.example/cb" />)
    await act(async () => pending[0]?.())
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })

  it('says so when the browser refuses to copy', async () => {
    stubClipboard(vi.fn().mockRejectedValue(new Error('denied')))
    render(<CopyValue id="cv" label="Token" value="abc" failedLabel="Copy failed" />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(await screen.findByRole('button', { name: 'Copy failed' })).toBeInTheDocument()
  })

  it('reports a failure when no clipboard API exists', async () => {
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: undefined })
    render(<CopyValue id="cv" label="Token" value="abc" />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(
      screen.getByRole('button', { name: 'Copy failed, select the value and copy it' }),
    ).toBeInTheDocument()
  })

  it('masks a secret value but still copies the real one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue id="cv" label="Token" value="s3cret" secret />)
    expect(screen.getByLabelText('Token')).toHaveAttribute('type', 'password')
    await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(writeText).toHaveBeenCalledWith('s3cret')
  })
})
