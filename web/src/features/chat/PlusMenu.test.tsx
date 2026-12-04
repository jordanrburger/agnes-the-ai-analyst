import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PlusMenu, uploadAccept } from './PlusMenu'

const open = async () => {
  await userEvent.click(screen.getByRole('button'))
  return screen.findAllByRole('menuitem')
}

describe('PlusMenu', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('hands picked files to the same path as drag and drop', async () => {
    const onFiles = vi.fn()
    const onChoose = vi.fn()
    const file = new File(['a,b'], 'sales.csv', { type: 'text/csv' })
    const opened: HTMLInputElement[] = []
    vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(function (
      this: HTMLInputElement,
    ) {
      opened.push(this)
      Object.defineProperty(this, 'files', { value: [file] })
      this.dispatchEvent(new Event('change'))
    })
    render(
      <PlusMenu
        artifacts={false}
        disabled={false}
        mediaAccept=".png"
        onFiles={onFiles}
        onChoose={onChoose}
      />,
    )
    await open()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Upload files' }))
    expect(opened).toHaveLength(1)
    expect(opened[0]?.multiple).toBe(true)
    expect(opened[0]?.accept).toBe('.csv,.parquet,.xls,.xlsx,.png')
    expect(onFiles).toHaveBeenCalledWith([file])
    expect(onChoose).not.toHaveBeenCalled()
  })

  it('opens the table dialog from Spreadsheet to query', async () => {
    const onChoose = vi.fn()
    render(
      <PlusMenu
        artifacts={false}
        disabled={false}
        mediaAccept={undefined}
        onFiles={vi.fn()}
        onChoose={onChoose}
      />,
    )
    await open()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Spreadsheet to query' }))
    expect(onChoose).toHaveBeenCalledWith('data')
  })

  it('accepts data files plus the media types the instance allows', () => {
    expect(uploadAccept('.png,.pdf')).toBe('.csv,.parquet,.xls,.xlsx,.png,.pdf')
    expect(uploadAccept(undefined)).toBe('.csv,.parquet,.xls,.xlsx')
  })
})

describe('PlusMenu memory', () => {
  const base = {
    artifacts: false,
    disabled: false,
    mediaAccept: undefined,
    onFiles: () => {},
    onChoose: () => {},
  }

  it('has no memory item when the chat cannot change it', async () => {
    render(<PlusMenu {...base} />)
    await userEvent.click(screen.getByRole('button'))
    await screen.findAllByRole('menuitem')
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Chat without memory' })).toBeNull()
  })

  it('shows the memory state and toggles it', async () => {
    const onToggle = vi.fn()
    render(<PlusMenu {...base} memory={{ off: true, disabled: false, onToggle }} />)
    await userEvent.click(screen.getByRole('button'))
    const item = await screen.findByRole('menuitemcheckbox', { name: 'Chat without memory' })
    expect(item).toHaveAttribute('aria-checked', 'true')
    await userEvent.click(item)
    expect(onToggle).toHaveBeenCalledTimes(1)
  })

  it('locks the memory item when the chat is locked', async () => {
    render(<PlusMenu {...base} memory={{ off: false, disabled: true, onToggle: () => {} }} />)
    await userEvent.click(screen.getByRole('button'))
    const item = await screen.findByRole('menuitemcheckbox', { name: 'Chat without memory' })
    expect(item).toHaveAttribute('aria-checked', 'false')
    expect(item).toHaveAttribute('data-disabled')
  })
})
