import { Editor } from '@tiptap/core'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { blocks, matchBlocks } from './blocks'
import { turnInto } from './BubbleToolbar'
import { editorExtensions } from './extensions'
import { SlashCommands } from './SlashCommands'
import { SLASH_HINT, SlashMenu, openSlash, slashMatch, type SlashStorage } from './slashMenu'

function make(content = 'Per diem follows the table.\n') {
  const element = document.createElement('div')
  document.body.appendChild(element)
  const editor = new Editor({
    element,
    extensions: [...editorExtensions(), SlashMenu],
    content,
    contentType: 'markdown',
  })
  editor.commands.focus('end')
  return editor
}

function typeText(editor: Editor, text: string) {
  for (const char of text) {
    const { from, to } = editor.state.selection
    const handled = editor.view.someProp('handleTextInput', (f) =>
      f(editor.view, from, to, char, () => editor.state.tr.insertText(char, from, to)),
    )
    if (!handled) editor.view.dispatch(editor.state.tr.insertText(char, from, to))
  }
}

function key(editor: Editor, name: string) {
  const event = new KeyboardEvent('keydown', { key: name, bubbles: true })
  editor.view.someProp('handleKeyDown', (f) => f(editor.view, event))
}

function newLine(editor: Editor) {
  editor.chain().focus('end').splitBlock().run()
}

describe('slash menu trigger', () => {
  it('opens on / at the start of a line or after a space, and not inside a word', () => {
    const editor = make()
    try {
      newLine(editor)
      typeText(editor, '/he')
      expect(slashMatch(editor.state)?.query).toBe('he')
      editor.commands.setContent('a/b', { contentType: 'markdown' })
      editor.commands.focus('end')
      expect(slashMatch(editor.state)).toBeNull()
      typeText(editor, ' /')
      expect(slashMatch(editor.state)?.query).toBe('')
    } finally {
      editor.destroy()
    }
  })

  it('closes on Esc, keeps the text, and opens again for a new /', () => {
    const editor = make()
    try {
      newLine(editor)
      typeText(editor, '/xyz')
      key(editor, 'Escape')
      expect(slashMatch(editor.state)).toBeNull()
      expect(editor.state.doc.lastChild?.textContent).toBe('/xyz')
      typeText(editor, 'w')
      expect(slashMatch(editor.state)).toBeNull()
      editor.commands.deleteRange({
        from: editor.state.selection.from - 5,
        to: editor.state.selection.from,
      })
      typeText(editor, '/bul')
      expect(slashMatch(editor.state)?.query).toBe('bul')
    } finally {
      editor.destroy()
    }
  })

  it('stays shut inside a code block', () => {
    const editor = make('```\nselect 1\n```\n')
    try {
      editor.commands.focus(5)
      typeText(editor, ' /')
      expect(slashMatch(editor.state)).toBeNull()
    } finally {
      editor.destroy()
    }
  })
})

describe('slash helpers', () => {
  it('takes back the / that the + button typed when the menu is dismissed', () => {
    const editor = make()
    try {
      newLine(editor)
      openSlash(editor)
      expect(slashMatch(editor.state)?.query).toBe('')
      key(editor, 'Escape')
      expect(slashMatch(editor.state)).toBeNull()
      expect(editor.state.doc.textContent).not.toContain('/')
    } finally {
      editor.destroy()
    }
  })

  it('hints at / on the focused empty line of a document that has text', () => {
    const editor = make()
    try {
      newLine(editor)
      vi.spyOn(editor, 'isFocused', 'get').mockReturnValue(true)
      editor.view.dispatch(editor.state.tr)
      expect(editor.view.dom.textContent).toContain(SLASH_HINT)
      typeText(editor, 'x')
      expect(editor.view.dom.textContent).not.toContain(SLASH_HINT)
    } finally {
      editor.destroy()
    }
  })

  it('opens the link dialog on Mod-k', () => {
    const editor = make()
    const onLink = vi.fn()
    try {
      ;(editor.storage as unknown as { slashMenu: SlashStorage }).slashMenu.onLink = onLink
      editor.commands.keyboardShortcut('Mod-k')
      expect(onLink).toHaveBeenCalled()
    } finally {
      editor.destroy()
    }
  })
})

describe('block matching', () => {
  it('finds formulas by math words and offers media only when it can be stored', () => {
    expect(matchBlocks(blocks('document'), 'latex').map((b) => b.id)).toEqual([
      'formulaInline',
      'formulaBlock',
    ])
    expect(blocks('document').find((b) => b.id === 'image')?.label).toBe('Image')
    expect(blocks('document', { media: true }).find((b) => b.id === 'image')?.label).toBe(
      'Image, video or audio',
    )
  })

  it('finds blocks by label start first, then by a known word', () => {
    expect(matchBlocks(blocks('document'), 'head').map((b) => b.id)).toEqual(['h1', 'h2', 'h3'])
    expect(matchBlocks(blocks('document'), 'todo').map((b) => b.id)).toEqual(['task'])
    expect(matchBlocks(blocks('document'), 'hr').map((b) => b.id)).toContain('divider')
    expect(matchBlocks(blocks('slides'), 'page').map((b) => b.label)).toEqual(['Page break'])
  })
})

describe('SlashCommands', () => {
  it('opens the formula dialog for a formula on its own line', () => {
    const editor = make()
    const onFormula = vi.fn()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={onFormula} />,
      )
      act(() => typeText(editor, '/display'))
      expect(screen.getByText('Formula on its own line')).toBeInTheDocument()
      act(() => key(editor, 'Enter'))
      expect(onFormula).toHaveBeenCalledWith('block')
      expect(editor.state.doc.textContent).not.toContain('/formula')
    } finally {
      editor.destroy()
    }
  })

  it('names video and audio when the artifact can hold them', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands
          editor={editor}
          mode="document"
          media
          onImage={vi.fn()}
          onFormula={vi.fn()}
        />,
      )
      act(() => typeText(editor, '/video'))
      expect(screen.getByText('Image, video or audio')).toBeInTheDocument()
    } finally {
      editor.destroy()
    }
  })

  it('turns the line into the picked block and removes what was typed', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, '/bul'))
      expect(screen.getByText('Bulleted list')).toBeInTheDocument()
      act(() => key(editor, 'Enter'))
      expect(editor.isActive('bulletList')).toBe(true)
      expect(editor.state.doc.textContent).not.toContain('/bul')
    } finally {
      editor.destroy()
    }
  })

  it('picks the right block even when Enter comes before the menu redraws', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => {
        typeText(editor, '/bul')
        key(editor, 'Enter')
      })
      expect(editor.isActive('bulletList')).toBe(true)
      expect(editor.state.doc.textContent).not.toContain('/bul')
    } finally {
      editor.destroy()
    }
  })

  it('moves with the arrow keys and picks with a click', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, '/head'))
      act(() => key(editor, 'ArrowDown'))
      act(() => key(editor, 'Enter'))
      expect(editor.isActive('heading', { level: 2 })).toBe(true)
      newLine(editor)
      act(() => typeText(editor, '/'))
      fireEvent.click(screen.getByText('Quote'))
      expect(editor.isActive('blockquote')).toBe(true)
    } finally {
      editor.destroy()
    }
  })

  it('starts each new menu on its first item, not on the last pick', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, '/'))
      act(() => key(editor, 'ArrowUp'))
      act(() => key(editor, 'Enter'))
      expect(editor.isActive('heading')).toBe(false)
      newLine(editor)
      act(() => {
        typeText(editor, '/he')
        key(editor, 'Enter')
      })
      expect(editor.isActive('heading', { level: 1 })).toBe(true)
      expect(editor.state.doc.textContent).not.toContain('/')
    } finally {
      editor.destroy()
    }
  })

  it('lets Enter make a new line after a bare / that nobody pointed at', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, 'A or /'))
      const blocksBefore = editor.state.doc.childCount
      act(() => key(editor, 'Enter'))
      expect(editor.state.doc.textContent).toContain('A or /')
      expect(editor.state.doc.childCount).toBe(blocksBefore + 1)
    } finally {
      editor.destroy()
    }
  })

  it('keeps Esc inside the menu so the page does not also act on it', () => {
    const editor = make()
    const outside = vi.fn()
    document.addEventListener('keydown', outside)
    try {
      newLine(editor)
      typeText(editor, '/xy')
      editor.view.dom.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      expect(slashMatch(editor.state)).toBeNull()
      expect(outside).not.toHaveBeenCalled()
    } finally {
      document.removeEventListener('keydown', outside)
      editor.destroy()
    }
  })

  it('asks for the image through the dialog instead of inserting', () => {
    const editor = make()
    const onImage = vi.fn()
    try {
      newLine(editor)
      render(
        <SlashCommands editor={editor} mode="document" onImage={onImage} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, '/ima'))
      act(() => key(editor, 'Enter'))
      expect(onImage).toHaveBeenCalled()
      expect(editor.state.doc.textContent).not.toContain('/ima')
    } finally {
      editor.destroy()
    }
  })

  it('says why a table or divider cannot go inside a list', () => {
    const editor = make('- Lunch\n')
    try {
      editor.commands.focus(8)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      act(() => typeText(editor, ' /tab'))
      expect(screen.getByText('Not available inside a list, quote or table.')).toBeInTheDocument()
      act(() => key(editor, 'Enter'))
      expect(editor.isActive('table')).toBe(false)
    } finally {
      editor.destroy()
    }
  })

  it('shows every item disabled while the editor is locked', () => {
    const editor = make()
    try {
      newLine(editor)
      render(
        <SlashCommands
          editor={editor}
          mode="document"
          lockedReason="The editor is still loading."
          onImage={vi.fn()}
          onFormula={vi.fn()}
        />,
      )
      act(() => typeText(editor, '/'))
      expect(screen.getAllByText('The editor is still loading.').length).toBe(
        blocks('document').length,
      )
      act(() => key(editor, 'Enter'))
      expect(editor.state.doc.textContent).toContain('/')
    } finally {
      editor.destroy()
    }
  })
})

describe('table actions in the menu', () => {
  it('lists the table actions first while the cursor is in a table and runs them', () => {
    const editor = make('| A | B |\n| --- | --- |\n| 1 | 2 |\n')
    try {
      editor.commands.focus(4)
      expect(editor.isActive('table')).toBe(true)
      render(
        <SlashCommands editor={editor} mode="document" onImage={vi.fn()} onFormula={vi.fn()} />,
      )
      const rows = editor.view.dom.querySelectorAll('tr').length
      act(() => typeText(editor, ' /row'))
      expect(screen.getByText('Add row below')).toBeInTheDocument()
      act(() => key(editor, 'Enter'))
      expect(editor.view.dom.querySelectorAll('tr').length).toBe(rows + 1)
      expect(editor.state.doc.textContent).not.toContain('/row')
    } finally {
      editor.destroy()
    }
  })
})

describe('turn into', () => {
  it('moves between headings, lists, quotes and text without leaving wrappers behind', () => {
    const editor = make('- Lunch up to 250 CZK\n')
    try {
      editor.commands.focus('end')
      turnInto(editor, 'document', 'ordered')
      expect(editor.isActive('orderedList')).toBe(true)
      expect(editor.isActive('bulletList')).toBe(false)
      turnInto(editor, 'document', 'h2')
      expect(editor.isActive('heading', { level: 2 })).toBe(true)
      expect(editor.isActive('orderedList')).toBe(false)
      turnInto(editor, 'document', 'quote')
      expect(editor.isActive('blockquote')).toBe(true)
      turnInto(editor, 'document', 'quote')
      expect(editor.isActive('blockquote')).toBe(false)
      turnInto(editor, 'document', 'quote')
      turnInto(editor, 'document', 'text')
      expect(editor.isActive('blockquote')).toBe(false)
      expect(editor.isActive('paragraph')).toBe(true)
      expect(editor.state.doc.textContent).toBe('Lunch up to 250 CZK')
    } finally {
      editor.destroy()
    }
  })
})
