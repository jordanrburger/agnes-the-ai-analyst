import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CopyValue } from './CopyValue'

afterEach(() => {
  vi.unstubAllGlobals()
})

function stubClipboard(writeText: (value: string) => Promise<void>) {
  vi.stubGlobal('navigator', { ...window.navigator, clipboard: { writeText } })
}

function announcement(container: HTMLElement) {
  return container.querySelector('[aria-live="polite"]')
}

describe('CopyValue', () => {
  it('renders without a TooltipProvider and labels the value it shows', () => {
    render(<CopyValue label="Redirect URL" value="https://example.com/cb" />)
    const box = screen.getByRole('button', { name: 'Redirect URL' })
    expect(box).toHaveTextContent('https://example.com/cb')
  })

  it('copies the value and announces it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    const { container } = render(<CopyValue label="Redirect URL" value="https://example.com/cb" />)
    await userEvent.click(screen.getByRole('button', { name: 'Redirect URL' }))
    expect(writeText).toHaveBeenCalledWith('https://example.com/cb')
    await waitFor(() => expect(announcement(container)).toHaveTextContent('Copied'))
  })

  it('drops the announcement once the value changes', async () => {
    stubClipboard(vi.fn().mockResolvedValue(undefined))
    const { container, rerender } = render(
      <CopyValue label="Redirect URL" value="https://a.example/cb" />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Redirect URL' }))
    await waitFor(() => expect(announcement(container)).toHaveTextContent('Copied'))
    rerender(<CopyValue label="Redirect URL" value="https://b.example/cb" />)
    expect(announcement(container)).toHaveTextContent('')
  })

  it('does not let a late copy of an older value announce a newer one', async () => {
    const pending: Array<() => void> = []
    stubClipboard(() => new Promise<void>((resolve) => pending.push(resolve)))
    const { container, rerender } = render(
      <CopyValue label="Redirect URL" value="https://a.example/cb" />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Redirect URL' }))
    rerender(<CopyValue label="Redirect URL" value="https://b.example/cb" />)
    await act(async () => pending[0]?.())
    expect(announcement(container)).toHaveTextContent('')
  })

  it('keeps the newer confirmation when an older copy finishes last', async () => {
    const pending: Array<() => void> = []
    stubClipboard(() => new Promise<void>((resolve) => pending.push(resolve)))
    const { container, rerender } = render(
      <CopyValue label="Redirect URL" value="https://a.example/cb" />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Redirect URL' }))
    rerender(<CopyValue label="Redirect URL" value="https://b.example/cb" />)
    await userEvent.click(screen.getByRole('button', { name: 'Redirect URL' }))
    await act(async () => pending[1]?.())
    await waitFor(() => expect(announcement(container)).toHaveTextContent('Copied'))
    await act(async () => pending[0]?.())
    expect(announcement(container)).toHaveTextContent('Copied')
  })

  it('announces nothing when the browser refuses to copy', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    stubClipboard(vi.fn().mockRejectedValue(new Error('denied')))
    const { container } = render(<CopyValue label="Token" value="abc" />)
    await userEvent.click(screen.getByRole('button', { name: 'Token' }))
    await waitFor(() => expect(error).toHaveBeenCalled())
    expect(announcement(container)).toHaveTextContent('')
    error.mockRestore()
  })

  it('masks a secret value but still copies the real one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    stubClipboard(writeText)
    render(<CopyValue label="Token" value="s3cret" secret />)
    const box = screen.getByRole('button', { name: 'Token' })
    expect(box).not.toHaveTextContent('s3cret')
    await userEvent.click(box)
    expect(writeText).toHaveBeenCalledWith('s3cret')
  })

  it('reveals a secret value on request', async () => {
    render(<CopyValue label="Token" value="s3cret" secret />)
    await userEvent.click(screen.getByRole('button', { name: 'Show value' }))
    expect(screen.getByRole('button', { name: 'Token' })).toHaveTextContent('s3cret')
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

function stubSelectionCopy(allowed: () => boolean): string[] {
  const copied: string[] = []
  const execCommand = vi.fn((command: string) => {
    const field = Array.from(document.querySelectorAll('textarea')).at(-1)
    if (command !== 'copy' || !field || !allowed()) return false
    copied.push(field.value.slice(field.selectionStart, field.selectionEnd))
    return true
  })
  Object.defineProperty(document, 'execCommand', { value: execCommand, configurable: true })
  return copied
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

  it('copies through the selection on a plain-http origin, where the async clipboard is missing', async () => {
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: undefined })
    const copied = stubSelectionCopy(() => true)
    try {
      render(<CopyValue label="Copy login command" obtain={() => Promise.resolve(SECRET)} />)
      await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
      expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
      expect(copied).toEqual([SECRET])
      expect(screen.queryByText(/Your browser blocked the clipboard/)).not.toBeInTheDocument()
    } finally {
      Reflect.deleteProperty(document, 'execCommand')
    }
  })

  it('copies the held value on the next click when a slow obtain outlived the first gesture', async () => {
    vi.stubGlobal('navigator', { ...window.navigator, clipboard: undefined })
    let gestureFresh = false
    const copied = stubSelectionCopy(() => gestureFresh)
    const obtain = vi.fn(() => Promise.resolve(SECRET))
    try {
      render(<CopyValue label="Copy login command" obtain={obtain} />)
      await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
      expect(await screen.findByText(/Your browser blocked the clipboard/)).toBeInTheDocument()
      gestureFresh = true
      await userEvent.click(screen.getByRole('button', { name: 'Copy login command' }))
      expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
      expect(copied).toEqual([SECRET])
      expect(obtain).toHaveBeenCalledTimes(1)
    } finally {
      Reflect.deleteProperty(document, 'execCommand')
    }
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
    expect(within(dialog).getByRole('textbox', { name: 'Copy login command' })).toHaveValue(SECRET)
    await userEvent.click(within(dialog).getAllByRole('button', { name: 'Close' }).at(-1)!)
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
