import { Editor } from '@tiptap/core'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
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

const VIDEO = 'https://youtu.be/dQw4w9WgXcQ'

function openWith(markdown: string) {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: prepare(markdown).body,
    contentType: 'markdown',
  })
  editor.commands.setTextSelection(2)
  return editor
}

function editLink(editor: Editor) {
  const attrs = editor.getAttributes('link')
  render(
    <LinkDialog
      initial={String(attrs.href ?? '')}
      initialEmbed={attrs.embed === true}
      targets={[]}
      onClose={() => undefined}
      onRemove={() => undefined}
      onApply={(href, label, embed) => applyLink(editor, href, label, embed)}
    />,
  )
}

function embedsSwitch(on: boolean) {
  const bootstrap = document.createElement('script')
  bootstrap.id = 'agnes-bootstrap'
  bootstrap.type = 'application/json'
  bootstrap.textContent = JSON.stringify({ switches: { artifact_embeds: on } })
  document.head.append(bootstrap)
}

describe('link dialog embed choice', () => {
  afterEach(() => {
    document.getElementById('agnes-bootstrap')?.remove()
  })

  it('offers Card or Link for a link Agnes can embed and writes the suffix', async () => {
    embedsSwitch(true)
    const editor = openWith(`[Demo](${VIDEO})\n`)
    editLink(editor)
    expect(screen.getByRole('radio', { name: /^Link/ }).getAttribute('aria-checked')).toBe('true')
    expect(
      screen.getByText('Cards work for Loom, YouTube, Vimeo, Figma, Google Docs and Sheets.'),
    ).toBeTruthy()
    expect(screen.queryByText(/^Shows as a link/)).toBeNull()
    expect(screen.getByText('YouTube · Play')).toBeTruthy()
    await userEvent.click(screen.getByRole('radio', { name: /^Card/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(composeMarkdown('', editor)).toBe(`[Demo](${VIDEO}){embed}\n`)
    editor.destroy()
  })

  it('drops the embed when the address changes to one Agnes cannot embed', async () => {
    embedsSwitch(true)
    const editor = openWith(`[Demo](${VIDEO}){embed}\n`)
    editLink(editor)
    expect(screen.getByRole('radio', { name: /^Card/ }).getAttribute('aria-checked')).toBe('true')
    const field = screen.getByLabelText('Web address')
    await userEvent.clear(field)
    await userEvent.type(field, 'https://example.com')
    expect(screen.queryByRole('radio', { name: /^Card/ })).toBeNull()
    expect(
      screen.getByText(
        'Shows as a link. Cards work for Loom, YouTube, Vimeo, Figma, Google Docs and Sheets.',
      ),
    ).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(composeMarkdown('', editor)).toBe('[Demo](https://example.com)\n')
    editor.destroy()
  })

  it('hides the choice with the switch off and keeps an existing embed on Apply', async () => {
    embedsSwitch(false)
    const editor = openWith(`[Demo](${VIDEO}){embed}\n`)
    editLink(editor)
    expect(screen.queryByRole('radio', { name: /^Card/ })).toBeNull()
    expect(screen.queryByText(/^Shows as a link/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(composeMarkdown('', editor)).toBe(`[Demo](${VIDEO}){embed}\n`)
    editor.destroy()
  })

  it('says Open on the card preview for a Google Sheet', () => {
    embedsSwitch(true)
    const sheet = 'https://docs.google.com/spreadsheets/d/abcdefghijklmnopqrstuvwxyz/edit'
    const editor = openWith(`[Budget](${sheet})\n`)
    editLink(editor)
    expect(screen.getByText('Google Sheets · Open')).toBeTruthy()
    expect(screen.getByText('Readers open it from the page.')).toBeTruthy()
    editor.destroy()
  })
})

describe('embed tag in the editor', () => {
  it('marks an embed with an EMBED tag that lights up when the cursor is in it', () => {
    const editor = openWith(`[Demo](${VIDEO}){embed} and more\n`)
    const tag = () => editor.view.dom.querySelector<HTMLElement>('[title="Shown as an embed"]')
    expect(tag()?.textContent).toBe('EMBED')
    expect(tag()?.dataset.selected).toBe('true')
    editor.commands.setTextSelection(editor.state.doc.content.size - 2)
    expect(tag()?.dataset.selected).toBe('false')
    editor.destroy()
  })
})
