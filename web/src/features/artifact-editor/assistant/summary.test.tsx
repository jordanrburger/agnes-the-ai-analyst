import { waitFor } from '@testing-library/react'
import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import type { EditorSlotContext } from '../slots'
import { insertSummary, summaryPosition } from '../transaction'
import {
  documentText,
  hasSummarizableText,
  maxDocumentChars,
  summaryPreview,
  summaryShown,
} from './summary'
import { nearbyText } from './diagram'
import { storeFor } from './store'
import { chatMocks } from './chatMocks'

const made: Editor[] = []

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

const SUMMARY = 'Revenue grew while costs stayed flat.'

function turn(summary: string, reply = 'Added a summary.') {
  return {
    turn_id: 't1',
    reply,
    summary,
    base_revision: 1,
    charged: 'settled' as const,
  }
}

function harness(
  editor: Editor,
  answers: Array<ReturnType<typeof turn>> = [turn(SUMMARY)],
  options: { insert?: 'applied' | 'refused'; revision?: () => number } = {},
) {
  const queue = [...answers]
  const assistSummary = vi.fn(async () => queue.shift() ?? turn(SUMMARY))
  const assistOutcome = vi.fn(async () => undefined)
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: options.revision ?? (() => 1),
    getFrontMatter: () => '',
    insertSummary: (position: number, markdown: string) =>
      options.insert === 'refused'
        ? 'refused'
        : insertSummary(editor, position, markdown, editorExtensions),
    api: { assistSummary, assistOutcome, ...chatMocks() },
  } as unknown as EditorSlotContext
  return { ctx, store: storeFor(editor), assistSummary, assistOutcome }
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('the summary preview shows its emphasis', () => {
  it('renders bold and italic as elements in the document preview, with no asterisks', async () => {
    const editor = open('Why we do this.\n')
    const { ctx, store } = harness(editor, [turn('Costs of the **steam engine** and *its* fuel.')])
    await store.sendSummary(ctx)
    await waitFor(() => expect(summaryShown(editor)).toBe(true))
    const box = editor.view.dom.querySelector('[data-assistant-summary]') as HTMLElement
    expect(box.querySelector('strong')?.textContent).toBe('steam engine')
    expect(box.querySelector('em')?.textContent).toBe('its')
    expect(box.textContent).not.toContain('*')
  })

  it('shows markup from the model as literal text', async () => {
    const editor = open('Why we do this.\n')
    const { ctx, store } = harness(editor, [turn('A <b>x</b> summary.')])
    await store.sendSummary(ctx)
    await waitFor(() => expect(summaryShown(editor)).toBe(true))
    const box = editor.view.dom.querySelector('[data-assistant-summary]') as HTMLElement
    expect(box.querySelector('b')).toBeNull()
    expect(box.textContent).toContain('<b>x</b>')
  })
})

describe('where the summary goes', () => {
  it('goes first when the body has no title, the header lives outside the document', () => {
    const editor = open('Why we do this.\n\n## Risks\n\nSupply and hiring.\n')
    expect(summaryPosition(editor.state.doc)).toBe(0)
    const { ctx } = harness(editor)
    expect(ctx.insertSummary(0, SUMMARY)).toBe('applied')
    expect(serializeBody(editor)).toBe(
      `${SUMMARY}\n\nWhy we do this.\n\n## Risks\n\nSupply and hiring.\n`,
    )
  })

  it('goes straight after a leading level-one title', () => {
    const editor = open('# Plan\n\nWhy we do this.\n\n# Later\n\nMore.\n')
    const { ctx } = harness(editor)
    expect(ctx.insertSummary(summaryPosition(editor.state.doc), SUMMARY)).toBe('applied')
    expect(serializeBody(editor)).toBe(
      `# Plan\n\n${SUMMARY}\n\nWhy we do this.\n\n# Later\n\nMore.\n`,
    )
  })

  it('goes after a leading heading of any level', () => {
    const editor = open('## Plan\n\nText.\n')
    const { ctx } = harness(editor)
    ctx.insertSummary(summaryPosition(editor.state.doc), SUMMARY)
    expect(serializeBody(editor)).toBe(`## Plan\n\n${SUMMARY}\n\nText.\n`)
  })

  it('skips rules and empty paragraphs in any order before the heading', () => {
    const editor = open('Text.\n')
    editor.commands.setContent({
      type: 'doc',
      content: [
        { type: 'horizontalRule' },
        { type: 'paragraph' },
        { type: 'horizontalRule' },
        { type: 'heading', attrs: { level: 3 }, content: [{ type: 'text', text: 'Plan' }] },
        { type: 'paragraph', content: [{ type: 'text', text: 'Text.' }] },
      ],
    })
    const { ctx } = harness(editor)
    ctx.insertSummary(summaryPosition(editor.state.doc), SUMMARY)
    const names = editor.state.doc.content.content.map((node) => node.type.name)
    expect(names).toEqual([
      'horizontalRule',
      'paragraph',
      'horizontalRule',
      'heading',
      'paragraph',
      'paragraph',
    ])
    expect(editor.state.doc.child(4).textContent).toBe(SUMMARY)
  })

  it('skips a paragraph holding only spaces but not one holding an image', () => {
    const heading = {
      type: 'heading',
      attrs: { level: 2 },
      content: [{ type: 'text', text: 'Plan' }],
    }
    const spaces = open('x\n')
    spaces.commands.setContent({
      type: 'doc',
      content: [{ type: 'paragraph', content: [{ type: 'text', text: '  \t ' }] }, heading],
    })
    const [blank, head] = [spaces.state.doc.child(0), spaces.state.doc.child(1)]
    expect(summaryPosition(spaces.state.doc)).toBe((blank?.nodeSize ?? 0) + (head?.nodeSize ?? 0))
    const picture = open('x\n')
    picture.commands.setContent({
      type: 'doc',
      content: [
        { type: 'paragraph', content: [{ type: 'image', attrs: { src: 'a.png' } }] },
        heading,
      ],
    })
    expect(summaryPosition(picture.state.doc)).toBe(0)
  })

  it('stays on the first slide when an empty paragraph precedes the first page break', () => {
    const editor = open('x\n')
    editor.commands.setContent({
      type: 'doc',
      content: [
        { type: 'paragraph' },
        { type: 'horizontalRule' },
        { type: 'heading', attrs: { level: 2 }, content: [{ type: 'text', text: 'Slide 2' }] },
      ],
    })
    expect(summaryPosition(editor.state.doc, 'slides')).toBe(0)
    expect(summaryPosition(editor.state.doc, 'document')).toBeGreaterThan(0)
  })

  it('goes at the top when a paragraph comes first', () => {
    const editor = open('Text.\n\n## Plan\n')
    const { ctx } = harness(editor)
    ctx.insertSummary(summaryPosition(editor.state.doc), SUMMARY)
    expect(serializeBody(editor).startsWith(`${SUMMARY}\n\nText.`)).toBe(true)
  })

  it('stays inside the first slide and never lands before a slide break', () => {
    const editor = open('# Intro\n\nOpening.\n\n---\n\n# Next\n\nMore.\n')
    const { ctx } = harness(editor)
    ctx.insertSummary(summaryPosition(editor.state.doc), SUMMARY)
    const body = serializeBody(editor)
    expect(body.indexOf(SUMMARY)).toBeGreaterThan(body.indexOf('# Intro'))
    expect(body.indexOf(SUMMARY)).toBeLessThan(body.indexOf('---'))

    const leading = open('---\n\n# Intro\n\nOpening.\n')
    harness(leading).ctx.insertSummary(summaryPosition(leading.state.doc), SUMMARY)
    const text = serializeBody(leading)
    expect(text.indexOf('---')).toBeLessThan(text.indexOf(SUMMARY))
    expect(text.indexOf('# Intro')).toBeLessThan(text.indexOf(SUMMARY))
  })

  it('refuses a position that is not a block boundary and an empty summary', () => {
    const editor = open('# Plan\n\nText.\n')
    expect(insertSummary(editor, 3, SUMMARY, editorExtensions)).toBe('refused')
    expect(insertSummary(editor, 0, '   ', editorExtensions)).toBe('refused')
  })
})

describe('what the editor will insert', () => {
  it('accepts a summary of two paragraphs and a list, links and code the person asked for', () => {
    const editor = open('# Plan\n\nText.\n')
    const position = summaryPosition(editor.state.doc)
    const summary = [
      'First **point** with a [link](https://example.com) and `code`.',
      '',
      'Second paragraph.',
      '',
      '- one',
      '- two',
    ].join('\n')
    expect(insertSummary(editor, position, summary, editorExtensions)).toBe('applied')
    const names: string[] = []
    editor.state.doc.forEach((node) => names.push(node.type.name))
    expect(names).toEqual(['heading', 'paragraph', 'paragraph', 'bulletList', 'paragraph'])
  })

  it('still refuses what the editor cannot keep and leaves the document untouched', () => {
    const editor = open('# Plan\n\nText.\n')
    const position = summaryPosition(editor.state.doc)
    for (const bad of ['A <b>bold</b> claim.', 'Costs &copy; more', 'A note[^1]\n\n[^1]: text']) {
      expect(insertSummary(editor, position, bad, editorExtensions)).toBe('refused')
    }
    expect(serializeBody(editor)).toBe('# Plan\n\nText.\n')
  })

  it('puts the summary under the title even when the page starts with an empty line', () => {
    const editor = new Editor({
      extensions: editorExtensions(),
      content: '<p></p><h1>Plan</h1><p>Text</p>',
    })
    made.push(editor)
    const position = summaryPosition(editor.state.doc)
    expect(insertSummary(editor, position, SUMMARY, editorExtensions)).toBe('applied')
    const names: string[] = []
    editor.state.doc.forEach((node) => names.push(node.type.name))
    expect(names).toEqual(['paragraph', 'heading', 'paragraph', 'paragraph'])
    expect(editor.state.doc.child(2).textContent).toBe(SUMMARY)
  })
})

describe('what is sent', () => {
  it('removes a web address from image alt text and one split across formatting', () => {
    const editor = open(
      [
        '![https://private.example/reset?token=SECRET](image.png)',
        '',
        'Open https://private.example/reset?token=**SECRET**&x=1 now.',
        '',
        '## Heading https://h.example/**SECRET**',
        '',
      ].join('\n'),
    )
    const result = documentText(editor)
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.text).toContain('Open')
    for (const hidden of ['SECRET', 'private.example', 'h.example']) {
      expect(result.text).not.toContain(hidden)
    }
  })

  it('removes web addresses from the text, in paragraphs and in table cells', () => {
    const editor = open(
      [
        'Visit https://private.example/reset?token=SECRET and www.internal.example/x now.',
        '',
        '| Link | Note |',
        '| ---- | ---- |',
        '| https://cell.example/a?k=SECRET | fine |',
        '',
      ].join('\n'),
    )
    const result = documentText(editor)
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.text).toContain('Visit')
    expect(result.text).toContain('fine')
    for (const hidden of ['SECRET', 'private.example', 'internal.example', 'cell.example']) {
      expect(result.text).not.toContain(hidden)
    }
  })

  it('leaves out code, embedded blocks, image sources and link addresses, and keeps table cells', () => {
    const editor = open(
      [
        '# Plan',
        '',
        'Intro with `secret_token_123` inline and a [link text](https://private.example/x?k=abc).',
        '',
        '```',
        'api_key = "hunter2"',
        '```',
        '',
        '<div><!-- hidden note -->embedded</div>',
        '',
        '![chart alt](data:image/png;base64,AAAA)',
        '',
        '| Region | Sales |',
        '| ------ | ----- |',
        '| North | 12 |',
        '',
        'Closing words.',
        '',
      ].join('\n'),
    )
    const result = documentText(editor)
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.text).toContain('Intro with')
    expect(result.text).toContain('link text')
    expect(result.text).toContain('chart alt')
    expect(result.text).toContain('North')
    expect(result.text).toContain('Closing words.')
    for (const hidden of [
      'secret_token_123',
      'private.example',
      'hunter2',
      'hidden note',
      'embedded',
      'data:image',
      'AAAA',
    ]) {
      expect(result.text).not.toContain(hidden)
    }
  })

  it('refuses a document over the cap before asking anything', async () => {
    const long = Array.from({ length: 400 }, (_, i) => `Paragraph ${i} ${'word '.repeat(10)}`).join(
      '\n\n',
    )
    const editor = open(long)
    const result = documentText(editor)
    expect(result.ok).toBe(false)
    const { ctx, store, assistSummary } = harness(editor)
    store.sendSummary(ctx)
    expect(store.get().phase).toBe('failed')
    expect(store.get().failure?.message).toBeTruthy()
    expect(assistSummary).not.toHaveBeenCalled()
    expect(maxDocumentChars()).toBe(16000)
  })

  it('treats a document with nothing but code or an empty page as nothing to summarize', async () => {
    expect(hasSummarizableText(open('').state.doc)).toBe(false)
    expect(hasSummarizableText(open('```\ncode\n```\n').state.doc)).toBe(false)
    expect(hasSummarizableText(open('<div>x</div>\n').state.doc)).toBe(false)
    expect(hasSummarizableText(open('Some words.\n').state.doc)).toBe(true)
    expect(hasSummarizableText(open('$$x^2$$\n').state.doc)).toBe(true)
    expect(hasSummarizableText(open('$x$\n').state.doc)).toBe(true)

    const editor = open('```\ncode only\n```\n')
    const { ctx, store, assistSummary } = harness(editor)
    store.sendSummary(ctx)
    expect(store.get().phase).toBe('failed')
    expect(assistSummary).not.toHaveBeenCalled()
  })
})

describe('proposing and accepting a summary', () => {
  it('shows the summary at its place, Accept is one undo step and reports accepted once', async () => {
    const editor = open('# Plan\n\nWhy we do this.\n')
    const before = serializeBody(editor)
    const { ctx, store, assistSummary, assistOutcome } = harness(editor)
    store.sendSummary(ctx)
    expect(store.get().phase).toBe('pending')
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    expect(assistSummary).toHaveBeenCalledTimes(1)
    const [, body] = assistSummary.mock.calls[0] as unknown as [string, { markdown: string }]
    expect(body.markdown).toContain('Why we do this.')
    expect(summaryShown(editor)).toBe(true)
    expect(summaryPreview(editor)?.text).toBe(SUMMARY)
    expect(serializeBody(editor)).toBe(before)

    store.accept(ctx)
    expect(store.get().phase).toBe('applied')
    expect(serializeBody(editor)).toBe(`# Plan\n\n${SUMMARY}\n\nWhy we do this.\n`)
    expect(summaryShown(editor)).toBe(false)
    expect(assistOutcome).toHaveBeenCalledTimes(1)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'accepted', 0)

    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
  })

  it('reports rejected and changes nothing on Reject', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    const before = serializeBody(editor)
    const { ctx, store, assistOutcome } = harness(editor)
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.reject(ctx)
    expect(store.get().phase).toBe('idle')
    expect(summaryShown(editor)).toBe(false)
    expect(serializeBody(editor)).toBe(before)
    expect(assistOutcome).toHaveBeenCalledWith('wc', 't1', 'rejected', 0)
  })

  it('refines the summary on a follow-up, sending the earlier turn as history', async () => {
    const editor = open('# Plan\n\nWhy we do this.\n')
    const { ctx, store, assistSummary } = harness(editor, [
      turn(SUMMARY),
      { ...turn('Costs stayed flat.', 'Shorter.'), turn_id: 't2' },
    ])
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))

    store.followUpSummary(ctx, { message: 'Make it shorter' })
    expect(store.get().phase).toBe('pending')
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    expect(assistSummary).toHaveBeenCalledTimes(2)
    const [, second] = assistSummary.mock.calls[1] as unknown as [
      string,
      { message: string; history: Array<{ instruction: string; proposal_markdown: string }> },
    ]
    expect(second.message).toBe('Make it shorter')
    expect(second.history).toEqual([
      {
        instruction: 'Add a summary at the top',
        reply: 'Added a summary.',
        proposal_markdown: SUMMARY,
        turn_id: 't1',
      },
    ])
    expect(store.get().proposal).toBe('Costs stayed flat.')
    expect(summaryPreview(editor)?.text).toBe('Costs stayed flat.')
    expect(store.get().turnId).toBe('t2')

    store.accept(ctx)
    expect(serializeBody(editor)).toContain('# Plan\n\nCosts stayed flat.\n\nWhy we do this.')
  })

  it('keeps the earlier summary when a follow-up only gets a reply', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    const { ctx, store } = harness(editor, [turn(SUMMARY), turn('', 'It is already short.')])
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.followUpSummary(ctx, { message: 'Shorter' })
    await waitFor(() => expect(store.get().answer).toBe('It is already short.'))
    expect(store.get().phase).toBe('summary')
    expect(store.get().proposal).toBe(SUMMARY)
    expect(summaryPreview(editor)?.text).toBe(SUMMARY)
  })

  it('shows a reply and inserts nothing when the model says there is a summary already', async () => {
    const editor = open('# Plan\n\nSummary: it works.\n')
    const before = serializeBody(editor)
    const { ctx, store, assistOutcome } = harness(editor, [
      turn('', 'The document already opens with a summary.'),
    ])
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('reply'))
    expect(store.get().reply).toBe('The document already opens with a summary.')
    expect(summaryShown(editor)).toBe(false)
    expect(serializeBody(editor)).toBe(before)
    expect(assistOutcome).not.toHaveBeenCalled()
  })
})

describe('when the document changes', () => {
  it('shows the summary as stale with Ask again when the document changed while the model was working', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    const { ctx, store, assistSummary } = harness(editor)
    assistSummary.mockImplementation(async () => {
      editor.commands.insertContentAt(editor.state.doc.content.size, '<p>typed meanwhile</p>')
      return turn(SUMMARY)
    })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    expect(store.get().canApply).toBe(false)
    expect(summaryShown(editor)).toBe(false)
    const typed = serializeBody(editor)
    store.accept(ctx)
    expect(serializeBody(editor)).toBe(typed)
  })

  it('refuses to accept after a late edit and touches nothing', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    const { ctx, store, assistOutcome } = harness(editor)
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    editor.commands.insertContentAt(editor.state.doc.content.size, '<p>late edit</p>')
    const typed = serializeBody(editor)
    expect(summaryShown(editor)).toBe(false)
    expect(store.get().canApply).toBe(false)
    store.accept(ctx)
    expect(serializeBody(editor)).toBe(typed)
    expect(assistOutcome).not.toHaveBeenCalled()
  })

  it('sends the current revision with a follow-up after the document was saved again', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    let revision = 1
    const { ctx, store, assistSummary } = harness(editor, [turn(SUMMARY), turn(SUMMARY)], {
      revision: () => revision,
    })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    revision = 4
    store.followUpSummary(ctx, { message: 'shorter' })
    await waitFor(() => expect(assistSummary).toHaveBeenCalledTimes(2))
    const body = (assistSummary.mock.calls[1] as unknown[])[1] as { base_revision: number }
    expect(body.base_revision).toBe(4)
  })

  it('keeps the proposal and says so when the insert is refused', async () => {
    const editor = open('# Plan\n\nWhy.\n')
    const before = serializeBody(editor)
    const { ctx, store, assistOutcome } = harness(editor, [turn(SUMMARY)], { insert: 'refused' })
    store.sendSummary(ctx)
    await waitFor(() => expect(store.get().phase).toBe('summary'))
    store.accept(ctx)
    expect(store.get().canApply).toBe(false)
    expect(store.get().applyNote).toContain('Nothing was changed')
    expect(serializeBody(editor)).toBe(before)
    expect(assistOutcome).not.toHaveBeenCalled()
  })
})

describe('formulas in the summary text', () => {
  it('sends a formula as its source, with dollars unescaped', () => {
    const editor = open('Energy is $E=mc^2$ here.\n\n$$\na+b\n$$\n')
    const result = documentText(editor)
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.text).toContain('$E=mc^2$')
      expect(result.text).toContain('$$\na+b\n$$')
    }
  })
})

describe('formulas in diagram context', () => {
  it('hands the source of a formula to the diagram request', () => {
    const editor = open('Plot $y=x^2$\n\n$$E=mc^2$$\n\nNext\n')
    const text = nearbyText(editor.state.doc, editor.state.doc.content.size)
    expect(text).toContain('Plot $y=x^2$')
    expect(text).toContain('$$E=mc^2$$')
  })
})
