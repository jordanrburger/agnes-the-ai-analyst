import { TooltipProvider } from '@keboola/design'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { commentEditorView, typeComment } from './commentEditorTesting'
import { EDITOR_ACTIONS } from './editorEdits'
import { IssueCommentEditor, hintFor } from './IssueCommentEditor'

function Harness({
  initial = '',
  max = 20,
  spy,
}: {
  initial?: string
  max?: number
  spy?: (v: string) => void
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
        placeholder="Write…"
        maxLength={max}
      />
      <button type="button" onClick={() => setValue('')}>
        reset
      </button>
    </TooltipProvider>
  )
}

function editor(container: HTMLElement) {
  const content = container.querySelector<HTMLElement>('.cm-content')
  if (!content) throw new Error('no editor')
  return commentEditorView(content)
}

describe('IssueCommentEditor', () => {
  it('reports typed text and counts it', () => {
    const spy = vi.fn()
    const { container } = render(<Harness spy={spy} />)
    typeComment(container.querySelector<HTMLElement>('.cm-content')!, 'hello')
    expect(spy).toHaveBeenLastCalledWith('hello')
    expect(screen.getByText('5 / 20')).toBeTruthy()
  })

  it('labels the editable area', () => {
    const { container } = render(<Harness />)
    const content = container.querySelector('.cm-content')
    expect(content?.id).toBe('draft')
    expect(content?.getAttribute('aria-labelledby')).toBe('draft-label')
    expect(screen.getByRole('toolbar', { name: 'Formatting' })).toBeTruthy()
  })

  it('applies a toolbar action to the selection', () => {
    const spy = vi.fn()
    const { container } = render(<Harness initial="make this bold" spy={spy} />)
    const view = editor(container)
    act(() => view.dispatch({ selection: { anchor: 5, head: 9 } }))
    fireEvent.click(screen.getByRole('button', { name: /^Bold/ }))
    expect(spy).toHaveBeenLastCalledWith('make **this** bold')
  })

  it('refuses input past the limit and announces it', () => {
    const spy = vi.fn()
    const { container } = render(<Harness initial="0123456789" max={12} spy={spy} />)
    const view = editor(container)
    act(() => view.dispatch({ selection: { anchor: 10 } }))
    typeComment(view.contentDOM, 'abc')
    expect(view.state.doc.toString()).toBe('0123456789')
    expect(spy).not.toHaveBeenCalled()
    expect(screen.getByRole('status').textContent).toContain('12 character limit')
  })

  it('clears when the draft is reset from outside', () => {
    const { container } = render(<Harness initial="sent text" />)
    fireEvent.click(screen.getByText('reset'))
    expect(editor(container).state.doc.toString()).toBe('')
    expect(screen.getByText('0 / 20')).toBeTruthy()
  })
})

describe('hintFor', () => {
  it('names the shortcut for the platform', () => {
    const bold = EDITOR_ACTIONS[0]!
    expect(hintFor(bold, true)).toBe('Bold (Cmd+B)')
    expect(hintFor(bold, false)).toBe('Bold (Ctrl+B)')
    expect(
      hintFor(
        EDITOR_ACTIONS.find((a) => a.id === 'quote')!,
        true,
      ),
    ).toBe('Quote')
  })
})
