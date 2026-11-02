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
  it('writes a page link back unchanged', () => {
    const editor = open(`[x](agnes-page:${ID})\n`)
    expect(composeMarkdown('', editor)).toBe(`[x](agnes-page:${ID})\n`)
    editor.destroy()
  })

  it('keeps a malformed page link as written and does not resolve it to a page', () => {
    const known = open('[x](agnes-page:home)\n')
    const editor = open('[x](agnes-page:home?a=1)\n')
    expect(composeMarkdown('', editor)).toBe('[x](agnes-page:home?a=1)\n')
    expect(editor.view.dom.querySelector('[title]')?.getAttribute('title')).not.toBe(
      known.view.dom.querySelector('[title]')?.getAttribute('title'),
    )
    known.destroy()
    editor.destroy()
  })

  it('sets a page link on a selection', () => {
    const editor = open('hello\n')
    editor
      .chain()
      .selectAll()
      .setLink({ href: pageHref('home') })
      .run()
    expect(composeMarkdown('', editor)).toBe('[hello](agnes-page:home)\n')
    editor.destroy()
  })

  it('titles a known page link and a missing one differently, and an ordinary link not at all', () => {
    const known = open('[x](agnes-page:home)\n')
    const missing = open(`[x](agnes-page:${ID})\n`)
    const plain = open('[x](https://example.com)\n')
    const knownTitle = known.view.dom.querySelector('[title]')?.getAttribute('title')
    const missingTitle = missing.view.dom.querySelector('[title]')?.getAttribute('title')
    expect(knownTitle).toBeTruthy()
    expect(missingTitle).toBeTruthy()
    expect(knownTitle).not.toBe(missingTitle)
    expect(plain.view.dom.querySelector('[title]')).toBeNull()
    for (const editor of [known, missing, plain]) editor.destroy()
  })

  it('updates the title when the targets change', () => {
    let targets = linkTargets({ pages: [], drafts: [], current: { id: '', title: '' } })
    const prepared = prepare(`[x](agnes-page:${ID})\n`)
    const editor = new Editor({
      extensions: editorExtensions({ getLinkTargets: () => targets }),
      content: prepared.body,
      contentType: 'markdown',
    })
    const before = editor.view.dom.querySelector('[title]')?.getAttribute('title')
    targets = linkTargets({
      pages: [{ id: ID, title: 'Zebra', position: 1, artifact_id: 'a', source_type: 'markdown' }],
      drafts: [],
      current: { id: '', title: '' },
    })
    editor.view.dispatch(editor.state.tr.setMeta(PAGE_LINK_REFRESH, 'x'))
    const after = editor.view.dom.querySelector('[title]')?.getAttribute('title')
    expect(after).not.toBe(before)
    expect(after).toContain('Zebra')
    editor.destroy()
  })
})
