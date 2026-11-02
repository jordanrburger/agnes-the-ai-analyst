import { Editor } from '@tiptap/core'
import { describe, expect, it } from 'vitest'
import { composeMarkdown, prepare } from './document'
import { editorExtensions } from './extensions'
import { PAGE_LINK_REFRESH, linkTargets, pageHref } from './pageLinks'

const ID = `ap_${'a'.repeat(32)}`

function open(markdown: string) {
  const targets = linkTargets({ pages: [], drafts: [], current: { id: '', title: '' } })
  const prepared = prepare(markdown)
  return new Editor({
    extensions: editorExtensions({ getLinkTargets: () => targets }),
    content: prepared.body,
    contentType: 'markdown',
  })
}

describe('page links in the editor', () => {
  it('loads a page link as a link mark and writes it back', () => {
    const editor = open(`[x](agnes-page:${ID})\n`)
    expect(editor.getHTML()).toContain(`href="agnes-page:${ID}"`)
    expect(composeMarkdown('', editor)).toBe(`[x](agnes-page:${ID})\n`)
    editor.destroy()
  })

  it('does not keep a page link with an extra part as a link', () => {
    const editor = open('[x](agnes-page:home?a=1)\n')
    expect(editor.getHTML()).not.toContain('href="agnes-page:')
    editor.destroy()
  })

  it('sets a page link on a selection and titles it on hover', () => {
    const editor = open('hello\n')
    editor
      .chain()
      .selectAll()
      .setLink({ href: pageHref('home') })
      .run()
    expect(composeMarkdown('', editor)).toBe('[hello](agnes-page:home)\n')
    editor.view.dispatch(editor.state.tr.setMeta(PAGE_LINK_REFRESH, 'x'))
    expect(editor.view.dom.querySelector('[title="Link to page: Homepage"]')).not.toBeNull()
    editor.destroy()
  })

  it('marks a link to a missing page', () => {
    const editor = open(`[x](agnes-page:${ID})\n`)
    expect(editor.view.dom.querySelector('[title="Page not found"]')).not.toBeNull()
    editor.destroy()
  })
})
