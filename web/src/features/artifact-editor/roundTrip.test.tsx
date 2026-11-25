import { Editor, type JSONContent } from '@tiptap/core'
import { describe, expect, it } from 'vitest'
import {
  composeMarkdown,
  contentKey,
  contentWritesBack,
  prepare,
  serializeBody,
  serializeContent,
  verifyRoundTrip,
  writesBackSame,
} from './document'
import { blockRows, changesOf, codeHunks, compile, segments, splitBlocks } from './compare'
import { editorExtensions } from './extensions'
import { detectMode, withMode } from './frontMatter'
import { locateQuote } from './highlight'
import { KEPT, MATH_CORPUS, MODES, REFUSED } from './roundTrip.corpus'
import { texOf } from './math'
import { blocksNumbering, insideOrderedAt } from './mathNodes'

type Opened = { refusal: string } | { editor: Editor; frontMatter: string }

function open(markdown: string): Opened {
  const prepared = prepare(markdown)
  if (prepared.refusal) return { refusal: prepared.refusal }
  const editor = new Editor({
    extensions: editorExtensions(),
    content: prepared.body,
    contentType: 'markdown',
  })
  const bad = verifyRoundTrip(editor, prepared.body, () => editorExtensions())
  if (bad) {
    editor.destroy()
    return { refusal: bad }
  }
  return { editor, frontMatter: prepared.frontMatter }
}

function save(markdown: string, edit?: (editor: Editor) => void): string {
  const opened = open(markdown)
  if ('refusal' in opened) throw new Error(`refused: ${opened.refusal}`)
  try {
    edit?.(opened.editor)
    return composeMarkdown(opened.frontMatter, opened.editor)
  } finally {
    opened.editor.destroy()
  }
}

describe('what the editor writes back', () => {
  it.each(KEPT)('$name', ({ input, output, verbatim }) => {
    const written = save(input)
    expect(written).toBe(output)
    for (const part of verbatim ?? []) expect(written).toContain(part)
    expect(save(written)).toBe(written)
  })

  it.each(MATH_CORPUS)(
    'reads formulas in $name as the server does',
    ({ source, inline, display }) => {
      const editor = new Editor({
        extensions: editorExtensions(),
        content: source,
        contentType: 'markdown',
      })
      const found: { inline: string[]; display: string[] } = { inline: [], display: [] }
      editor.state.doc.descendants((node) => {
        if (node.type.name !== 'mathInline' && node.type.name !== 'mathBlock') return true
        const { tex, display: isDisplay } = texOf(String(node.attrs.raw))
        found[isDisplay ? 'display' : 'inline'].push(tex)
        return true
      })
      editor.destroy()
      expect(found.inline).toEqual(inline)
      expect(found.display).toEqual(display)
    },
  )

  it('reads the embed suffix into the link it follows and shows one chip per embed link', () => {
    const editor = new Editor({
      element: document.createElement('div'),
      extensions: editorExtensions(),
      content:
        '[**Demo** clip](https://youtu.be/dQw4w9WgXcQ "Watch"){embed}[Site](https://example.com) and [a][1]{embed}\n\n[1]: https://vimeo.com/76979871\n',
      contentType: 'markdown',
    })
    const links: { text: string; href: unknown; embed: unknown }[] = []
    editor.state.doc.descendants((node) => {
      const mark = node.marks.find((m) => m.type.name === 'link')
      if (node.isText && mark)
        links.push({ text: node.text ?? '', href: mark.attrs.href, embed: mark.attrs.embed })
      return true
    })
    expect(links).toEqual([
      { text: 'Demo', href: 'https://youtu.be/dQw4w9WgXcQ', embed: true },
      { text: ' clip', href: 'https://youtu.be/dQw4w9WgXcQ', embed: true },
      { text: 'Site', href: 'https://example.com', embed: false },
      { text: 'a', href: 'https://vimeo.com/76979871', embed: true },
    ])
    expect(editor.view.dom.querySelectorAll('[title="Shown as an embed"]')).toHaveLength(2)
    editor.destroy()
  })

  it.each([
    ['a label holding ){embed}', '[a ){embed} b](https://youtu.be/dQw4w9WgXcQ){embed}\n'],
    ['a title holding ){embed}', '[t](https://youtu.be/dQw4w9WgXcQ "x ){embed} y"){embed}\n'],
    ['a code span holding ]{embed}', '[`x]{embed}` y](https://youtu.be/dQw4w9WgXcQ){embed}\n'],
    [
      'link text longer than 8192 characters',
      `[${'word '.repeat(2000)}end](https://youtu.be/dQw4w9WgXcQ){embed}\n`,
    ],
  ])('reads the embed suffix after %s and writes it back unescaped', (_name, source) => {
    const editor = new Editor({
      extensions: editorExtensions(),
      content: source,
      contentType: 'markdown',
    })
    const embeds: unknown[] = []
    editor.state.doc.descendants((node) => {
      const mark = node.marks.find((m) => m.type.name === 'link')
      if (node.isText && mark) embeds.push(mark.attrs.embed)
      return true
    })
    editor.destroy()
    expect(embeds.length).toBeGreaterThan(0)
    expect(embeds.every((embed) => embed === true)).toBe(true)
    expect(save(source)).toBe(source)
  })

  it.each([
    ['text in brackets', '[a](https://youtu.be/dQw4w9WgXcQ){embed}(text)\n'],
    ['another link', '[a](https://youtu.be/dQw4w9WgXcQ){embed}[b](https://example.com)\n'],
  ])('reads the embed suffix when %s follows it straight away', (_name, source) => {
    const editor = new Editor({
      extensions: editorExtensions(),
      content: source,
      contentType: 'markdown',
    })
    const links: Array<{ href: string; embed: boolean }> = []
    editor.state.doc.descendants((node) => {
      const mark = node.marks.find((m) => m.type.name === 'link')
      if (node.isText && mark) links.push({ href: mark.attrs.href, embed: mark.attrs.embed })
      return true
    })
    editor.destroy()
    expect(links[0]).toEqual({ href: 'https://youtu.be/dQw4w9WgXcQ', embed: true })
    expect(links.slice(1).every((link) => link.embed === false)).toBe(true)
    expect(save(source)).toBe(source)
  })

  it('escapes a typed {embed} right after an ordinary link so it stays text', () => {
    const written = save('[Site](https://example.com) x\n', (editor) => {
      editor.commands.insertContentAt(5, '{embed}')
    })
    expect(written).toBe('[Site](https://example.com)\\{embed} x\n')
  })

  it('keeps an unchanged formula byte for byte when a neighbouring paragraph is edited', () => {
    const written = save('Intro\n\nUse $a\\_b$ and \\(x\\_1\\) here\n', (editor) => {
      editor.commands.insertContentAt(1, 'New ')
    })
    expect(written).toContain('New Intro')
    expect(written).toContain('$a\\_b$')
    expect(written).toContain('\\(x\\_1\\)')
  })

  it.each([
    ['https://example.com/$x$\n', 'https://example.com/$x$'],
    ['<https://example.com/$x$>\n', 'https://example.com/$x$'],
    ['see https://example.com/a$x$b ok\n', 'https://example.com/a$x$b'],
    ['www.example.com/$x$\n', '$x$'],
    ['HTTPS://example.com/$x$\n', 'HTTPS://example.com/$x$'],
  ])('opens %j without leaking a placeholder', (source, kept) => {
    const written = save(source)
    expect(written).toContain(kept)
    expect(written).not.toMatch(/[⁂]/)
  })

  it('does not reuse placeholders between two documents opened one after the other', () => {
    const first = save('$x$ and $y$\n')
    const second = save('⁂0⁂ and ⁂abcdefghijkl0⁂\n')
    expect(first).toBe('$x$ and $y$\n')
    expect(second).toBe('⁂0⁂ and ⁂abcdefghijkl0⁂\n')
  })

  it('keeps the own indentation of a formula inside a bullet item', () => {
    const opened = open('- $$\n    x\n  $$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(serializeBody(opened.editor)).toBe('- $$\n    x\n  $$\n')
    opened.editor.destroy()
  })

  it('opens a numbered-list display formula as plain text and writes it back byte for byte, save after save', () => {
    const input = '1. item\n\n   $$\n   x\n   $$\n'
    const opened = open(input)
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(JSON.stringify(opened.editor.getJSON())).not.toContain('math')
    const written = serializeBody(opened.editor)
    opened.editor.destroy()
    expect(written).not.toContain('\\$')
    expect(written).toBe(input)
    expect(save(written)).toBe(written)
  })

  it.each([
    '1. item\n   ```\n   x\n   1. command\n   y\n   ```\n2. next\n',
    '1. item\n   - sub\n    ```\n    x\n    y\n    ```\n2. next\n',
    '1. item\n   - sub\n    ~~~\n    x\n    y\n    ~~~\n2. next\n',
    '1. item\n   - sub\n    ```\n    x\n    y\n2. next\n',
    '1. item\n   1. sub\n\n   ```\n   x\n   y\n   ```\n2. next\n',
    '    1. item\n    ```\n    x\n    1. command\n    y\n    ```\n2. next\n',
  ])('refuses a numbered list with a fence that the library reads differently: %j', (input) => {
    const opened = open(input)
    expect('refusal' in opened).toBe(true)
    if ('editor' in opened) opened.editor.destroy()
  })

  it('applies the numbered-list fallback only to that formula, not to the same text elsewhere', () => {
    const opened = open('1. item\n\n   $$\n   x\n   $$\n\nElsewhere $$ x $$ here\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const found: string[] = []
    opened.editor.state.doc.descendants((node) => {
      if (node.type.name.startsWith('math'))
        found.push(`${node.type.name}:${String(node.attrs.raw)}`)
      return true
    })
    const written = serializeBody(opened.editor)
    opened.editor.destroy()
    expect(found).toEqual(['mathInline:$$ x $$'])
    expect(written).toContain('Elsewhere $$ x $$ here')
    expect(written).not.toContain('\\$')
  })

  it('treats a display formula under any list nesting with a numbered ancestor as plain text', () => {
    for (const source of [
      '1. item\n\n   - nested\n\n     $$\n     x\n     $$\n',
      '- item\n\n  1. nested\n\n     $$\n     x\n     $$\n',
      '1. item\n\n   \\[\n   x\n   \\]\n',
      '1. item\n\n   > $$\n   > x\n   > $$\n',
    ]) {
      const opened = open(source)
      if ('refusal' in opened) throw new Error(`${source}: ${opened.refusal}`)
      expect(JSON.stringify(opened.editor.getJSON())).not.toContain('math')
      expect(serializeBody(opened.editor)).not.toContain('\\$')
      opened.editor.destroy()
    }
  })

  it('keeps escaped dollars escaped in a list without a numbered item', () => {
    const opened = open('- item\n\n  \\$\\$\n  x\n  \\$\\$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(JSON.stringify(opened.editor.getJSON())).not.toContain('math')
    const written = serializeBody(opened.editor)
    opened.editor.destroy()
    expect(written).toContain('\\$\\$')
    expect(save(written)).toBe(written)
  })

  it('escapes dollars written right after a link, not only inside it', () => {
    const opened = open('[http://e.test/](https://other.test)\\$x\\$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(JSON.stringify(opened.editor.getJSON())).not.toContain('math')
    const written = serializeBody(opened.editor)
    opened.editor.destroy()
    expect(written).toContain('\\$x\\$')
    expect(save(written)).toBe(written)
  })

  it('writes a multi-line display formula on one line when its list becomes numbered', () => {
    const opened = open('- item\n\n  $$x\n  y$$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    opened.editor.commands.setTextSelection(3)
    opened.editor.chain().focus().toggleOrderedList().run()
    const written = serializeBody(opened.editor)
    expect(written).toContain('$$x y$$')
    expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
    opened.editor.destroy()
    const again = open(written)
    if ('refusal' in again) throw new Error(again.refusal)
    const raws: string[] = []
    again.editor.state.doc.descendants((node) => {
      if (node.type.name.startsWith('math'))
        raws.push(`${node.type.name}:${String(node.attrs.raw)}`)
      return true
    })
    again.editor.destroy()
    expect(raws).toEqual(['mathBlock:$$x y$$'])
  })

  it('does not collapse a formula with a comment and blocks numbering for it', () => {
    const opened = open('- item\n\n  $$x %c\n  y$$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(blocksNumbering(opened.editor.state.doc, 0, opened.editor.state.doc.content.size)).toBe(
      true,
    )
    opened.editor.destroy()
    const plain = open('- item\n\n  $$x\n  y$$\n')
    if ('refusal' in plain) throw new Error(plain.refusal)
    expect(blocksNumbering(plain.editor.state.doc, 0, plain.editor.state.doc.content.size)).toBe(
      false,
    )
    plain.editor.destroy()
  })

  it('marks a whitespace-only change inside a formula as an edit and saves it', () => {
    const opened = open('$$\nx %c\n+y\n$$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const before = contentKey(opened.editor)
    opened.editor.commands.command(({ tr }) => {
      tr.setNodeMarkup(0, undefined, { raw: '$$\nx %c +y\n$$' })
      return true
    })
    expect(contentKey(opened.editor)).not.toBe(before)
    const written = serializeBody(opened.editor)
    opened.editor.destroy()
    expect(written).toBe('$$\nx %c +y\n$$\n')
    const again = open(written)
    if ('refusal' in again) throw new Error(again.refusal)
    const raws: string[] = []
    again.editor.state.doc.descendants((node) => {
      if (node.type.name === 'mathBlock') raws.push(String(node.attrs.raw))
      return true
    })
    again.editor.destroy()
    expect(raws).toEqual(['$$\nx %c +y\n$$'])
  })

  it('knows when a position sits in a list that has numbered items', () => {
    const where = (source: string, text: string) => {
      const editor = new Editor({
        extensions: editorExtensions(),
        content: source,
        contentType: 'markdown',
      })
      let found = false
      editor.state.doc.descendants((node, pos) => {
        if (node.isText && node.text?.includes(text)) found = insideOrderedAt(editor.state.doc, pos)
        return true
      })
      editor.destroy()
      return found
    }
    expect(where('1. item\n', 'item')).toBe(true)
    expect(where('- item\n\n  1. nested\n', 'item')).toBe(true)
    expect(where('- item\n', 'item')).toBe(false)
    expect(where('plain\n', 'plain')).toBe(false)
  })

  it('keeps the marks around a formula, not only the formula', () => {
    const opened = open('**$x$** and [$y$](http://e.test)\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const marks: string[][] = []
    opened.editor.state.doc.descendants((node) => {
      if (node.type.name === 'mathInline') marks.push(node.marks.map((mark) => mark.type.name))
      return true
    })
    opened.editor.destroy()
    expect(marks).toEqual([['bold'], ['link']])
  })

  it('opens an indented code block holding a formula without changing it', () => {
    const opened = open('    $a$\n')
    expect('refusal' in opened).toBe(false)
    if ('editor' in opened) {
      expect(serializeBody(opened.editor)).not.toContain('\\$')
      opened.editor.destroy()
    }
  })

  it('keeps \\mid and \\vert in a table cell', () => {
    const written = save('| m |\n| --- |\n| $a\\mid b$ |\n| $\\vert x \\vert$ |\n')
    expect(written).toContain('$a\\mid b$')
    expect(written).toContain('$\\vert x \\vert$')
    expect(save(written)).toBe(written)
  })

  it('writes a typed dollar pair as an escaped pair so it stays text', () => {
    const written = save('Start\n', (editor) => {
      editor.commands.insertContentAt(editor.state.doc.content.size - 1, ' pay $x$ now')
    })
    expect(written).toBe('Start pay \\$x\\$ now\n')
  })

  it('opens a document with a blank line inside dollars as plain text', () => {
    const opened = open('$$\na\n\n\nb\n$$\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(JSON.stringify(opened.editor.getJSON())).not.toContain('math')
    opened.editor.destroy()
  })

  it.each(REFUSED)('refuses a document with $name before anything is saved', ({ input }) => {
    expect(open(input)).toHaveProperty('refusal')
  })

  it('does not mistake a space typed at the end of a line for a change in meaning', () => {
    const opened = open('First line\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    opened.editor.commands.insertContentAt(
      opened.editor.state.doc.content.size - 1,
      'and a trailing space ',
    )
    const written = serializeBody(opened.editor)
    expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
    opened.editor.destroy()
  })

  it('refuses bold punctuation right after a word but can still save the text before it', () => {
    const opened = open('Ship by December\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const { editor } = opened
    editor.commands.setTextSelection(editor.state.doc.content.size - 1)
    editor.commands.insertContent(' soon')
    const before = editor.getJSON()
    editor.chain().setMark('bold').insertContent('!').run()
    expect(writesBackSame(editor, serializeBody(editor), () => editorExtensions())).toBe(false)
    const kept = serializeContent(editor, before)
    expect(kept).toBe('Ship by December soon\n')
    expect(contentWritesBack(before, kept, () => editorExtensions())).toBe(true)
    editor.destroy()
  })

  const PNG =
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='

  it.each([
    ['inline after text', { src: PNG, alt: 'image' }, false],
    ['without alt text', { src: PNG }, false],
    ['in its own paragraph', { src: PNG, alt: 'image' }, true],
    ['in its own paragraph without alt text', { src: PNG }, true],
  ])('saves an image inserted %s', (_name, attrs, ownParagraph) => {
    const opened = open('# Moje dovolená\n\nLetěli jsme letadlem. Je tu horko\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const chain = opened.editor.chain().focus('end')
    if (ownParagraph) chain.splitBlock()
    chain.setImage(attrs).run()
    const written = serializeBody(opened.editor)
    expect(written).toContain(`](${PNG})`)
    expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
    opened.editor.destroy()
  })

  describe('image width', () => {
    const sized = (width: string) => `# T\n\n![a](${PNG}){width=${width}}\n`

    it('reads the width after an image and writes it back', () => {
      const opened = open(sized('50%'))
      if ('refusal' in opened) throw new Error(opened.refusal)
      const image = opened.editor.getJSON().content?.[1]?.content?.[0] as JSONContent | undefined
      expect(image?.attrs?.width).toBe(50)
      const written = serializeBody(opened.editor)
      expect(written).toContain(`](${PNG}){width=50%}`)
      expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
      opened.editor.destroy()
    })

    it('saves a width set by resizing and reads it back as the same document', () => {
      const opened = open('# T\n\nText\n')
      if ('refusal' in opened) throw new Error(opened.refusal)
      opened.editor.chain().focus('end').setImage({ src: PNG, alt: 'a' }).run()
      let at = -1
      opened.editor.state.doc.descendants((node, pos) => {
        if (node.type.name === 'image') at = pos
      })
      opened.editor.view.dispatch(
        opened.editor.state.tr.setNodeMarkup(at, undefined, { src: PNG, alt: 'a', width: 35 }),
      )
      const written = serializeBody(opened.editor)
      expect(written).toContain('{width=35%}')
      expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
      opened.editor.destroy()
    })

    it('writes no attribute for an image without a width', () => {
      const opened = open(`![a](${PNG})\n`)
      if ('refusal' in opened) throw new Error(opened.refusal)
      expect(serializeBody(opened.editor)).not.toContain('{')
      opened.editor.destroy()
    })

    it.each(['abc', '9%', '101%', '50px', '050%'])(
      'keeps {width=%s} as plain text and does not refuse the document',
      (width) => {
        const opened = open(sized(width))
        if ('refusal' in opened) throw new Error(opened.refusal)
        const image = opened.editor.getJSON().content?.[1]?.content?.[0] as JSONContent | undefined
        expect(image?.type).toBe('image')
        expect(image?.attrs?.width ?? null).toBeNull()
        expect(serializeBody(opened.editor)).toContain(`{width=${width}}`)
        opened.editor.destroy()
      },
    )

    it.each([
      ['a single-quoted title', `![a](${PNG} 't'){width=50%}`],
      ['brackets in the alt text', `![a [b] c](${PNG}){width=50%}`],
      ['an image inside a list item', `- ![a](${PNG}){width=50%}`],
      ['an image inside bold text', `**![a](${PNG}){width=50%}**`],
    ])('sizes an image written with %s and does not refuse it', (_name, markdown) => {
      const opened = open(`${markdown}\n`)
      if ('refusal' in opened) throw new Error(opened.refusal)
      const written = serializeBody(opened.editor)
      expect(written).toContain('{width=50%}')
      expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
      opened.editor.destroy()
    })

    it.each(['', '{width=50%}'])(
      'puts an image on its own line inside a paragraph so later edits do not throw %s',
      (attr) => {
        const opened = open(`# T\n\ntext\n\n![image](${PNG})${attr}\n`)
        if ('refusal' in opened) throw new Error(opened.refusal)
        const { editor } = opened
        const last = editor.getJSON().content?.at(-1)
        expect(last?.type).toBe('paragraph')
        expect(last?.content?.[0]?.type).toBe('image')
        const { state } = editor
        editor.view.dispatch(
          state.tr.insert(state.doc.content.size, state.schema.nodes.paragraph!.create()),
        )
        editor.commands.insertContent('x')
        const written = serializeBody(editor)
        expect(writesBackSame(editor, written, () => editorExtensions())).toBe(true)
        editor.destroy()
      },
    )

    it('keeps an explicit 100% width', () => {
      const opened = open(`![a](${PNG}){width=100%}\n`)
      if ('refusal' in opened) throw new Error(opened.refusal)
      expect(serializeBody(opened.editor)).toContain('{width=100%}')
      opened.editor.destroy()
    })

    it('keeps the size of an image pasted as HTML', () => {
      const opened = open('Text\n')
      if ('refusal' in opened) throw new Error(opened.refusal)
      opened.editor.commands.insertContent(`<img src="${PNG}" style="width:35%;max-width:100%">`)
      expect(serializeBody(opened.editor)).toContain('{width=35%}')
      opened.editor.destroy()
    })

    it('writes literal text that looks like a width after an unsized image so it reads back as text', () => {
      const opened = open(`![a](${PNG})\\{width=40%}\n`)
      if ('refusal' in opened) throw new Error(opened.refusal)
      const written = serializeBody(opened.editor)
      expect(written).toContain(`](${PNG})\\{width=40%}`)
      expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(true)
      const reopened = open(written)
      if ('refusal' in reopened) throw new Error(reopened.refusal)
      expect(JSON.stringify(reopened.editor.getJSON())).not.toContain('"width":40')
      reopened.editor.destroy()
      opened.editor.destroy()
    })

    it('leaves a width attribute that is not after an image as text', () => {
      const opened = open('Some {width=50%} text\n')
      if ('refusal' in opened) throw new Error(opened.refusal)
      expect(serializeBody(opened.editor)).toBe('Some {width=50%} text\n')
      opened.editor.destroy()
    })
  })

  it('still refuses an image whose address was changed by the write', () => {
    const opened = open('# T\n\nText\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    opened.editor.chain().focus('end').setImage({ src: PNG, alt: 'a' }).run()
    const written = serializeBody(opened.editor).replace('iVBOR', 'iVBOS')
    expect(writesBackSame(opened.editor, written, () => editorExtensions())).toBe(false)
    opened.editor.destroy()
  })

  it('counts an indentation-only edit in a code block as a change', () => {
    const opened = open('```\na\n```\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    const before = contentKey(opened.editor)
    opened.editor.commands.insertContentAt(1, '  ')
    expect(contentKey(opened.editor)).not.toBe(before)
    expect(serializeBody(opened.editor)).toContain('  a')
    opened.editor.destroy()
  })

  it('finds a quote that spans two paragraphs', () => {
    const opened = open('First paragraph ends here.\n\nSecond paragraph starts here.\n')
    if ('refusal' in opened) throw new Error(opened.refusal)
    expect(
      locateQuote(opened.editor.state.doc, { exact: 'ends here. Second paragraph starts' }),
    ).not.toBeNull()
    opened.editor.destroy()
  })

  it('keeps the header and the parts it cannot edit when text changes around them', () => {
    const input =
      '---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# Title\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n```mermaid\ngraph TD\n  A-->B\n```\n\n<!-- keep -->\n\n---\n\nSecond page\n'
    const written = save(input, (editor) => {
      editor.commands.setTextSelection(1)
      editor.commands.insertContent('New ')
    })
    expect(written.startsWith('---\ntitle: T\nagnes:\n  mode: slides\n---\n\n# New Title\n')).toBe(
      true,
    )
    expect(written).toContain('```mermaid\ngraph TD\n  A-->B\n```\n')
    expect(written).toContain('<!-- keep -->\n')
    expect(written).toContain('\n---\n\nSecond page\n')
    expect(save(written)).toBe(written)
  })
})

describe('the document mode in the header', () => {
  it.each(MODES)('$name', ({ input, to, output }) => {
    expect(withMode(input, to)).toBe(output)
    if (output !== null) expect(detectMode(output)).toBe(to)
  })
})

describe('comparing my text with a newer version', () => {
  const mine = '# Plan\n\nIntro\n\n- one\n- two\n\nTail mine\n'
  const theirs = '# Plan\n\nIntro changed\n\n- one\n- two\n\nTail theirs\n\nExtra\n'

  it('rebuilds my text when nothing is taken and theirs when everything is', () => {
    const list = segments(mine, theirs)
    if (!list) throw new Error('no segments')
    const changes = changesOf(list)
    expect(changes.length).toBe(2)
    expect(compile(list, new Set())).toBe(mine)
    expect(compile(list, new Set(changes.map((change) => change.id)))).toBe(theirs)
  })

  it('takes only the chosen changes', () => {
    const list = segments(mine, theirs)
    if (!list) throw new Error('no segments')
    const [first] = changesOf(list)
    const mixed = compile(list, new Set([first?.id ?? -1]))
    expect(mixed).toContain('Intro changed')
    expect(mixed).toContain('Tail mine')
    expect(mixed).not.toContain('Tail theirs')
  })

  it('lists the changed lines in a unified diff', () => {
    const hunks = codeHunks(mine, theirs)
    const lines = (hunks ?? []).flatMap((hunk) => hunk.lines)
    expect(lines).toContainEqual({ kind: 'removed', text: 'Intro' })
    expect(lines).toContainEqual({ kind: 'added', text: 'Intro changed' })
  })

  it('marks blocks that only one side has', () => {
    const rows = blockRows(splitBlocks(mine), splitBlocks(theirs))
    expect(rows?.filter((row) => row.kind === 'mine').flatMap((row) => row.blocks)).toContain(
      'Tail mine',
    )
    expect(rows?.filter((row) => row.kind === 'theirs').flatMap((row) => row.blocks)).toEqual(
      expect.arrayContaining(['Tail theirs', 'Extra']),
    )
    expect(rows?.some((row) => row.kind === 'same')).toBe(true)
  })
})

describe('headers the server would not read as slides', () => {
  it('treats anchors, aliases and oversized headers as a plain document', () => {
    const slides = '---\nagnes:\n  mode: slides\n---\n\n'
    expect(detectMode(slides)).toBe('slides')
    expect(detectMode('---\nbase: &b {x: 1}\nagnes:\n  mode: slides\n---\n\n')).toBe('document')
    expect(detectMode('---\nagnes: {mode: slides, k: *b}\n---\n\n')).toBe('document')
    expect(detectMode('---\ntitle: "a *b"\nagnes:\n  mode: slides\n---\n\n')).toBe('slides')
    const padded = `---\nagnes:\n  mode: slides\npad: ${'x'.repeat(5000)}\n---\n\n`
    expect(detectMode(padded)).toBe('document')
    expect(withMode(padded, 'slides')).toBeNull()
  })
})
