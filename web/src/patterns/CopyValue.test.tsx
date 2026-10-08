import { act, render, screen, waitFor } from '@testing-library/react'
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

const SECRET = 'agnes login --token pat_example_secret'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function stubClipboardItem(
  write: (items: Array<{ items: Record<string, Promise<Blob>> }>) => Promise<void>,
) {
  vi.stubGlobal(
    'ClipboardItem',
    class {
      constructor(public items: Record<string, Promise<Blob>>) {}
    },
  )
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { ...window.navigator, clipboard: { write, writeText } })
  return writeText
}

describe('CopyValue obtaining its value on click', () => {
  it('writes through a ClipboardItem started inside the click and never shows the value', async () => {
    const pending = deferred<string>()
    const obtain = vi.fn(() => pending.promise)
    const written: Array<Promise<Blob>> = []
    const write = vi.fn(async (items: Array<{ items: Record<string, Promise<Blob>> }>) => {
      const blob = items[0]?.items['text/plain']
      if (blob) written.push(blob)
      await blob
    })
    const writeText = stubClipboardItem(write)
    const { container } = render(<CopyValue label="Copy login command" obtain={obtain} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(write).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Creating…' })).toBeDisabled()
    await act(async () => pending.resolve(SECRET))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(await (await written[0])?.text()).toBe(SECRET)
    expect(writeText).not.toHaveBeenCalled()
    expect(container.innerHTML).not.toContain(SECRET)
    expect(document.body.innerHTML).not.toContain(SECRET)
  })

  it('falls back to writeText once the value arrives when ClipboardItem is missing', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue label="Copy login command" obtain={() => Promise.resolve(SECRET)} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(writeText).toHaveBeenCalledWith(SECRET)
  })

  it('falls back to writeText when the ClipboardItem write is refused', async () => {
    const writeText = stubClipboardItem(() => Promise.reject(new Error('denied')))
    render(<CopyValue label="Copy login command" obtain={() => Promise.resolve(SECRET)} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(writeText).toHaveBeenCalledWith(SECRET)
  })

  it('obtains once however often the button is pressed while pending', async () => {
    const pending = deferred<string>()
    const obtain = vi.fn(() => pending.promise)
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    render(<CopyValue label="Copy login command" obtain={obtain} />)
    const button = screen.getByRole('button', { name: 'Copy login command' })
    await userEvent.click(button)
    await act(async () => {
      button.click()
      button.click()
    })
    expect(obtain).toHaveBeenCalledTimes(1)
    expect(button).toHaveAttribute('aria-busy', 'true')
    await act(async () => pending.resolve(SECRET))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('copies the held value again without obtaining a second one', async () => {
    const obtain = vi.fn(() => Promise.resolve(SECRET))
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue label="Copy login command" obtain={obtain} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Copied' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(2))
    expect(obtain).toHaveBeenCalledTimes(1)
  })

  it('reports a failed obtain and tries again on the next press', async () => {
    const obtain = vi
      .fn<() => Promise<string>>()
      .mockRejectedValueOnce(new Error('500'))
      .mockResolvedValueOnce(SECRET)
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue label="Copy login command" obtain={obtain} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByText('Could not create it. Try again.')).toBeInTheDocument()
    expect(writeText).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(obtain).toHaveBeenCalledTimes(2)
  })

  it('treats an empty value as a failed obtain', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue label="Copy login command" obtain={() => Promise.resolve('')} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByText('Could not create it. Try again.')).toBeInTheDocument()
    expect(writeText).not.toHaveBeenCalled()
  })

  it('offers a reveal-once dialog when the clipboard is blocked, and only once', async () => {
    const obtain = vi.fn(() => Promise.resolve(SECRET))
    const log = vi.spyOn(console, 'log')
    const error = vi.spyOn(console, 'error')
    const warn = vi.spyOn(console, 'warn')
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: undefined })
    render(<CopyValue label="Copy login command" obtain={obtain} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(await screen.findByText(/Your browser blocked the clipboard/)).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain(SECRET)
    await userEvent.click(screen.getByRole('button', { name: 'Show it once' }))
    const dialog = screen.getByRole('dialog', { name: 'Copy it now' })
    expect(dialog).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Copy login command' })).toHaveValue(SECRET)
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(screen.queryByRole('button', { name: 'Show it once' })).not.toBeInTheDocument()
    expect(obtain).toHaveBeenCalledTimes(1)
    for (const spy of [log, error, warn]) {
      for (const call of spy.mock.calls) expect(JSON.stringify(call)).not.toContain(SECRET)
    }
    log.mockRestore()
    error.mockRestore()
    warn.mockRestore()
  })

  it('ignores a value that arrives after unmount', async () => {
    const pending = deferred<string>()
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    const { unmount } = render(
      <CopyValue label="Copy login command" obtain={() => pending.promise} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    unmount()
    await act(async () => pending.resolve(SECRET))
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(writeText).not.toHaveBeenCalled()
  })

  it('does not let a ClipboardItem write a value that arrives after unmount', async () => {
    const pending = deferred<string>()
    const written: Array<Promise<Blob>> = []
    const writeText = stubClipboardItem(async (items) => {
      const blob = items[0]?.items['text/plain']
      if (blob) written.push(blob)
      await blob
    })
    const { unmount } = render(
      <CopyValue label="Copy login command" obtain={() => pending.promise} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    unmount()
    await act(async () => pending.resolve(SECRET))
    await expect(written[0]).rejects.toThrow()
    expect(writeText).not.toHaveBeenCalled()
  })

  it('announces creating and copied in the live region', async () => {
    const pending = deferred<string>()
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    const { container } = render(
      <CopyValue label="Copy login command" obtain={() => pending.promise} />,
    )
    const live = container.querySelector('[aria-live="polite"]')
    await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
    expect(live).toHaveTextContent('Creating…')
    await act(async () => pending.resolve(SECRET))
    await waitFor(() => expect(live).toHaveTextContent('Copied'))
  })
})
