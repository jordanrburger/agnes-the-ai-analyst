import { TooltipProvider } from '@keboola/design'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { typeComment } from './commentEditorTesting'
import { IssueCommentEditor } from './IssueCommentEditor'

function Harness({
  initial = '',
  max = 20,
  spy,
  onSubmit = () => {},
}: {
  initial?: string
  max?: number
  spy?: (v: string) => void
  onSubmit?: () => void
}) {
  const [value, setValue] = useState(initial)
  return (
    <TooltipProvider>
      <IssueCommentEditor
        id="draft"
        label="Reply"
        value={value}
        onChange={(next) => {
          spy?.(next)
          setValue(next)
        }}
        onSubmit={onSubmit}
        placeholder="Write…"
        maxLength={max}
      />
      <button type="button" onClick={() => setValue('')}>
        reset
      </button>
    </TooltipProvider>
  )
}

describe('IssueCommentEditor', () => {
  it('labels the editable box and links it to the counter', async () => {
    render(<Harness />)
    const box = await screen.findByLabelText('Reply')
    expect(box.getAttribute('contenteditable')).toBe('true')
    expect(box.id).toBe('draft')
    expect(box.getAttribute('aria-describedby')).toBe('draft-count')
    expect(screen.getByText('0 / 20')).toBeTruthy()
  })

  it('reports typed text as Markdown and counts it', async () => {
    const spy = vi.fn()
    render(<Harness spy={spy} />)
    const box = await screen.findByLabelText('Reply')
    typeComment(box, 'hello')
    await waitFor(() => expect(spy).toHaveBeenLastCalledWith('hello'))
    expect(screen.getByText('5 / 20')).toBeTruthy()
  })

  it('marks the box invalid and announces it when the draft is over the limit', async () => {
    render(<Harness initial={'x'.repeat(25)} max={20} />)
    const box = await screen.findByLabelText('Reply')
    await waitFor(() => expect(box.getAttribute('aria-invalid')).toBe('true'))
    expect(screen.getByText('25 / 20').className).toContain('tw:text-destructive')
    expect(screen.getByRole('status').textContent).toBe('Comment is over the 20 character limit.')
  })

  it('submits on Cmd/Ctrl+Enter', async () => {
    const onSubmit = vi.fn()
    render(<Harness initial="ready" onSubmit={onSubmit} />)
    const box = await screen.findByLabelText('Reply')
    act(() => box.focus())
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true })
    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('clears the box when the value is reset from outside', async () => {
    render(<Harness initial="draft text" />)
    const box = await screen.findByLabelText('Reply')
    await waitFor(() => expect(box.textContent).toBe('draft text'))
    fireEvent.click(screen.getByRole('button', { name: 'reset' }))
    await waitFor(() => expect(box.textContent).toBe(''))
    expect(screen.getByText('0 / 20')).toBeTruthy()
  })

  it('focuses the box when the label is clicked', async () => {
    render(<Harness />)
    const box = await screen.findByLabelText('Reply')
    fireEvent.click(screen.getByText('Reply'))
    expect(document.activeElement).toBe(box)
  })
})
