import { Editor } from '@tiptap/core'
import { describe, expect, it } from 'vitest'
import {
  agnesChangeCount,
  clearAgnesChanges,
  markAgnesChanges,
  pendingChanges,
  showChanges,
  stepAgnesChange,
  textChanges,
} from './agnesMarks'
import { editorExtensions } from './extensions'

function make(markdown: string) {
  const element = document.createElement('div')
  document.body.appendChild(element)
  return new Editor({
    element,
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
}

function agnesWrites(editor: Editor, markdown: string) {
  const before = editor.state.doc
  editor.commands.setContent(markdown, { contentType: 'markdown', emitUpdate: false })
  markAgnesChanges(editor, before)
}

describe('textChanges', () => {
  it('pairs the removed words with the words that replaced them', () => {
    const before = 'Revenue closed at $4.2M, up 9% on Q2.'
    const after = 'Revenue closed at $4.2M, up 11% on Q2.'
    expect(textChanges(before, after)).toEqual([
      { from: after.indexOf('11%'), to: after.indexOf('11%') + 3, removed: '9%' },
    ])
  })

  it('keeps a pure deletion as a change with nothing added', () => {
    const [change] = textChanges('Ship the self-serve pricing page.', 'Ship the pricing page.')
    expect(change?.removed).toBe('self-serve')
    expect(change?.to).toBe(change?.from)
  })
})

describe('Agnes change marks in the editor', () => {
  it('strikes the old words, highlights the new ones and counts the change', () => {
    const editor = make('Revenue for Q3 closed at **$4.2M**, up 9% on Q2.\n\nRisks are low.\n')
    try {
      agnesWrites(editor, 'Revenue for Q3 closed at **$4.2M**, up 11% on Q2.\n\nRisks are high.\n')
      expect(agnesChangeCount(editor.state)).toBe(2)
      const struck = Array.from(editor.view.dom.querySelectorAll('del.agnes-change-del'))
      expect(struck.map((node) => node.textContent)).toEqual(['9%', 'low.'])
      const added = Array.from(editor.view.dom.querySelectorAll('.agnes-change-mark'))
      expect(added.map((node) => node.textContent)).toEqual(['11%', 'high.'])
      expect(editor.getJSON()).toEqual(
        make('Revenue for Q3 closed at **$4.2M**, up 11% on Q2.\n\nRisks are high.\n').getJSON(),
      )
    } finally {
      editor.destroy()
    }
  })

  it('keeps the marks while the owner types and drops them when hidden', () => {
    const editor = make('Revenue grew 9% on Q2.\n')
    try {
      agnesWrites(editor, 'Revenue grew 11% on Q2.\n')
      editor.commands.insertContentAt(1, 'Total ')
      expect(editor.view.dom.querySelector('.agnes-change-mark')?.textContent).toBe('11%')
      stepAgnesChange(editor, 1)
      expect(agnesChangeCount(editor.state)).toBe(1)
      clearAgnesChanges(editor)
      expect(agnesChangeCount(editor.state)).toBe(0)
      expect(editor.view.dom.querySelector('.agnes-change-del')).toBeNull()
    } finally {
      editor.destroy()
    }
  })
})

describe('pending changes against the published version', () => {
  it('marks and counts every change since the published version, by hand or by Agnes', () => {
    const published = make('Revenue grew 9% on Q2.\n\n- Review APAC hiring.\n\nRisks are low.\n')
    const editor = make('Revenue grew 9% on Q2.\n\n- Review APAC hiring.\n\nRisks are low.\n')
    try {
      editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' Owner: Petra.')
      agnesWrites(
        editor,
        'Revenue grew 11% on Q2.\n\n- Review APAC and EMEA hiring.\n\nRisks are low. Owner: Petra.\n',
      )
      expect(showChanges(editor, published.state.doc)).toBe(3)
      expect(agnesChangeCount(editor.state)).toBe(3)
      expect(
        Array.from(editor.view.dom.querySelectorAll('.agnes-change-mark')).map(
          (node) => node.textContent,
        ),
      ).toEqual(['11%', 'and EMEA', 'Owner: Petra.'])
      clearAgnesChanges(editor)
      expect(pendingChanges(published.state.doc, editor.state.doc)).toBe(3)
    } finally {
      editor.destroy()
      published.destroy()
    }
  })
})
