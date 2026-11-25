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

  it('lists attach actions first, then set-up actions, one line each', async () => {
    render(
      <PlusMenu
        artifacts
        connection="mine"
        disabled={false}
        mediaAccept=".png"
        onFiles={vi.fn()}
        onChoose={vi.fn()}
      />,
    )
    const items = await open()
    expect(items.map((item) => item.textContent)).toEqual([
      'Upload files',
      'From another chat',
      'Artifact',
      'Spreadsheet to query',
      'Skill, agent or plugin',
      'Connections',
    ])
    expect(screen.getAllByRole('separator')).toHaveLength(1)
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
