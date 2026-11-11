import { Editor } from '@tiptap/core'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { composeMarkdown, prepare } from './document'
import { LinkDialog } from './EditorDialogs'
import { editorExtensions } from './extensions'
import { applyLink, type LinkTarget } from './pageLinks'

const idOf = (n: number) => `ap_${n.toString(16).padStart(32, '0')}`
const TARGETS: LinkTarget[] = [
  { id: 'home', title: 'Homepage' },
  ...['Alpha', 'Beta', 'Gamma', 'Delta', 'Methods', 'Results', 'Appendix'].map((title, i) => ({
    id: idOf(i + 1),
    title,
  })),
]

function open() {
  return new Editor({
    extensions: editorExtensions(),
    content: prepare('hello\n').body,
    contentType: 'markdown',
  })
}

function dialog(editor: Editor, targets: LinkTarget[]) {
  render(
    <LinkDialog
      initial=""
      targets={targets}
      onClose={() => undefined}
      onRemove={() => undefined}
      onApply={(href, label) => applyLink(editor, href, label)}
    />,
  )
}

describe('link dialog page list', () => {
  it('filters the pages by title and links the selection to the clicked one', async () => {
    const editor = open()
    editor.commands.selectAll()
    dialog(editor, TARGETS)
    await userEvent.type(screen.getByRole('searchbox', { name: /search pages/i }), 'meth')
    expect(screen.queryByText('Alpha')).toBeNull()
    await userEvent.click(screen.getByText('Methods'))
    expect(composeMarkdown('', editor)).toBe(`[hello](agnes-page:${idOf(5)})\n`)
    editor.destroy()
  })

  it('inserts the page title as the link text when nothing is selected', async () => {
    const editor = open()
    dialog(editor, TARGETS.slice(0, 3))
    expect(screen.queryByRole('searchbox')).toBeNull()
    await userEvent.click(screen.getByText('Homepage'))
    expect(composeMarkdown('', editor)).toContain('[Homepage](agnes-page:home)')
    editor.destroy()
  })
})
