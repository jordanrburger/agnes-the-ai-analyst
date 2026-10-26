import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { Composer, type ComposerProps } from './Composer'

function Harness(props: Partial<ComposerProps>) {
  const [value, setValue] = useState(props.value ?? '')
  return (
    <Composer
      label="Ask Agnes"
      placeholder="Ask anything"
      value={value}
      onChange={setValue}
      onSubmit={props.onSubmit ?? (() => {})}
      {...props}
    />
  )
}

describe('Composer', () => {
  it('sends the trimmed text on Enter and keeps Shift+Enter for a new line', async () => {
    const onSubmit = vi.fn()
    render(<Harness onSubmit={onSubmit} />)
    const box = screen.getByRole('textbox', { name: 'Ask Agnes' })
    await userEvent.type(box, '  Who owns revenue?{Shift>}{Enter}{/Shift}more  ')
    expect(onSubmit).not.toHaveBeenCalled()
    await userEvent.type(box, '{Enter}')
    expect(onSubmit).toHaveBeenCalledWith('Who owns revenue?\nmore')
  })

  it('cannot send an empty message', async () => {
    const onSubmit = vi.fn()
    render(<Harness onSubmit={onSubmit} />)
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    await userEvent.type(screen.getByRole('textbox'), '   {Enter}')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('keeps typing open and blocks only Send when sendDisabled', async () => {
    const onSubmit = vi.fn()
    render(<Harness sendDisabled onSubmit={onSubmit} />)
    const box = screen.getByRole('textbox')
    await userEvent.type(box, 'draft{Enter}')
    expect(box).toHaveValue('draft')
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('shows the hint as text while a draft is blocked from sending', async () => {
    render(<Harness sendDisabled hint="Select text first." />)
    expect(screen.queryByText('Select text first.')).toBeNull()
    await userEvent.type(screen.getByRole('textbox'), 'draft')
    expect(screen.getByText('Select text first.')).toBeInTheDocument()
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription('Select text first.')
  })

  it('offers Stop while Agnes works', async () => {
    const onStop = vi.fn()
    render(<Harness busy onStop={onStop} value="draft" />)
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(onStop).toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()
  })

  it('opens the add menu and runs the chosen item', async () => {
    const onSelect = vi.fn()
    render(
      <Harness
        addMenu={[{ id: 'doc', label: 'Image or document', hint: 'Or paste one', onSelect }]}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add to this message' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /Image or document/ }))
    expect(onSelect).toHaveBeenCalled()
  })

  it('hands pasted files to the page', async () => {
    const onFiles = vi.fn()
    render(<Harness onFiles={onFiles} />)
    const file = new File(['a,b'], 'data.csv', { type: 'text/csv' })
    const box = screen.getByRole('textbox')
    box.focus()
    await userEvent.paste({ files: [file] } as unknown as string)
    expect(onFiles).toHaveBeenCalledWith([file])
  })
})
