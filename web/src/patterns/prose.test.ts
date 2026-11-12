import { describe, expect, it } from 'vitest'
import {
  headingLabel,
  headingSlug,
  outlineOf,
  proseRemarkPlugin,
  sectionsRemarkPlugin,
  type MdNode,
} from './prose'

describe('headingSlug', () => {
  it('lowercases and collapses everything but letters and digits into hyphens', () => {
    expect(headingSlug('Using `agnes pull` daily')).toBe('using-agnes-pull-daily')
  })

  it('falls back to "section" for a heading with nothing sluggable', () => {
    expect(headingSlug('???')).toBe('section')
  })
})

describe('headingLabel', () => {
  it('drops inline markup and keeps link text', () => {
    expect(headingLabel('Run **`agnes pull`** and [read more](/x)')).toBe(
      'Run agnes pull and read more',
    )
  })
})

describe('outlineOf', () => {
  it('lists ATX headings with level, line and a deduplicated id', () => {
    const outline = outlineOf('# Title\n\n## Setup\n\ntext\n\n## Setup\n\n### Deep dive\n')
    expect(outline.map((h) => [h.level, h.line, h.id, h.text])).toEqual([
      [1, 1, 'title', 'Title'],
      [2, 3, 'setup', 'Setup'],
      [2, 7, 'setup-1', 'Setup'],
      [3, 9, 'deep-dive', 'Deep dive'],
    ])
  })

  it('ignores a # line inside a fenced code block', () => {
    const outline = outlineOf('## Real\n\n```bash\n# not a heading\n```\n\n## After\n')
    expect(outline.map((h) => h.id)).toEqual(['real', 'after'])
  })

  it('keeps a longer fence open until a fence at least as long closes it', () => {
    const outline = outlineOf('````\n```\n# inside\n````\n## Out\n')
    expect(outline.map((h) => h.id)).toEqual(['out'])
  })

  it('never hands out an id twice, even when a heading spells a generated suffix', () => {
    const ids = outlineOf('## Setup\n\n## Setup-1\n\n## Setup\n\n## Setup\n').map((h) => h.id)
    expect(ids).toEqual(['setup', 'setup-1', 'setup-2', 'setup-3'])
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('closes a fence only on a fence line with nothing but whitespace after it', () => {
    const outline = outlineOf('```\n```js\n## inside code\n```\n## Real\n')
    expect(outline.map((h) => h.id)).toEqual(['real'])
    expect(outlineOf('~~~\n~~~ \n## Out\n').map((h) => h.id)).toEqual(['out'])
  })

  it('lists an empty ATX heading the way the renderer does', () => {
    const outline = outlineOf('##\n\n## \n\n## Next\n')
    expect(outline.map((h) => [h.line, h.id, h.text])).toEqual([
      [1, 'section', ''],
      [3, 'section-1', ''],
      [5, 'next', 'Next'],
    ])
    expect(outlineOf('#hashtag')).toEqual([])
  })

  it('strips a closing run of hashes', () => {
    expect(outlineOf('## Heading ##\n')[0]?.text).toBe('Heading')
  })

  it('returns nothing for a document without headings', () => {
    expect(outlineOf('just text')).toEqual([])
  })
})

describe('proseRemarkPlugin', () => {
  const heading = (line: number, text: string): MdNode => ({
    type: 'heading',
    depth: 2,
    position: { start: { line } },
    children: [{ type: 'text', value: text }],
  })

  it('stamps each heading with the id the outline gave its line', () => {
    const tree: MdNode = { type: 'root', children: [heading(1, 'Setup'), heading(5, 'Setup')] }
    proseRemarkPlugin(outlineOf('## Setup\n\n\n\n## Setup\n'))()(tree)
    expect(tree.children?.map((n) => n.data?.hProperties?.id)).toEqual(['setup', 'setup-1'])
  })

  it('gives a heading the outline did not see a fresh id that collides with none', () => {
    const tree: MdNode = { type: 'root', children: [heading(1, 'Setup'), heading(9, 'Setup')] }
    proseRemarkPlugin(outlineOf('## Setup\n'))()(tree)
    expect(tree.children?.map((n) => n.data?.hProperties?.id)).toEqual(['setup', 'setup-1'])
  })

  it('turns a [!WARNING] marker into a warn callout and removes the marker', () => {
    const paragraph: MdNode = {
      type: 'paragraph',
      children: [{ type: 'text', value: '[!WARNING]\nDo not do this' }],
    }
    const quote: MdNode = { type: 'blockquote', children: [paragraph] }
    proseRemarkPlugin([])()({ type: 'root', children: [quote] })
    expect(quote.data?.hProperties?.['data-callout']).toBe('warn')
    expect(paragraph.children?.[0]?.value).toBe('Do not do this')
  })

  it('treats [!NOTE] as neutral and leaves an unmarked blockquote alone', () => {
    const note: MdNode = {
      type: 'blockquote',
      children: [{ type: 'paragraph', children: [{ type: 'text', value: '[!note] hello' }] }],
    }
    const plain: MdNode = {
      type: 'blockquote',
      children: [{ type: 'paragraph', children: [{ type: 'text', value: 'hello' }] }],
    }
    proseRemarkPlugin([])()({ type: 'root', children: [note, plain] })
    expect(note.data?.hProperties?.['data-callout']).toBe('neutral')
    expect(plain.data).toBeUndefined()
  })
})

describe('sectionsRemarkPlugin', () => {
  const heading = (depth: number): MdNode => ({ type: 'heading', depth, children: [] })
  const paragraph: MdNode = { type: 'paragraph', children: [] }

  it('starts a section at every h1 or h2 and keeps deeper headings inside it', () => {
    const tree: MdNode = {
      type: 'root',
      children: [paragraph, heading(2), paragraph, heading(3), heading(1), paragraph],
    }
    sectionsRemarkPlugin()()(tree)
    expect(tree.children?.map((s) => s.children?.length)).toEqual([1, 3, 2])
    expect(tree.children?.every((s) => s.data?.hName === 'section')).toBe(true)
  })

  it('leaves an empty document empty', () => {
    const tree: MdNode = { type: 'root', children: [] }
    sectionsRemarkPlugin()()(tree)
    expect(tree.children).toEqual([])
  })
})
