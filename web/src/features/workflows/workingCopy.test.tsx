import { act, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { setWorkingCopyChanged, useReportWorkingCopy, useWorkingCopyChanged } from './workingCopy'

function Reader({ id }: { id: string }) {
  return <p>{useWorkingCopyChanged(id) ? 'changed' : 'saved'}</p>
}

function Editor({ id, dirty }: { id: string; dirty: boolean }) {
  useReportWorkingCopy(id, dirty)
  return null
}

describe('the working copy of a workflow', () => {
  it('tells the page a draft is being edited, and stops when the editor goes away', () => {
    render(<Reader id="wf-1" />)
    expect(screen.getByText('saved')).toBeInTheDocument()
    const editor = render(<Editor id="wf-1" dirty />)
    expect(screen.getByText('changed')).toBeInTheDocument()
    editor.unmount()
    expect(screen.getByText('saved')).toBeInTheDocument()
    act(() => setWorkingCopyChanged('wf-2', true))
    expect(screen.getByText('saved')).toBeInTheDocument()
    act(() => setWorkingCopyChanged('wf-2', false))
  })
})
