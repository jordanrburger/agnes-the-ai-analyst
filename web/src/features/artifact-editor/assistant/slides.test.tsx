import { waitFor } from '@testing-library/react'
import { Editor } from '@tiptap/core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { serializeBody } from '../document'
import { editorExtensions } from '../extensions'
import { detectMode } from '../frontMatter'
import type { EditorSlotContext } from '../slots'
import { insertSlideBreaks } from '../transaction'
import { buildOutline, slideBreakPositions, slideBreaksShown } from './slides'
import { storeFor } from './store'
import { chatMocks } from './chatMocks'

const made: Editor[] = []

const DOCUMENT =
  '# Plan\n\nWhy we do this.\n\n## Risks\n\nSupply and hiring.\n\n## Next steps\n\nShip it.\n'

function open(markdown: string): Editor {
  const editor = new Editor({
    extensions: editorExtensions(),
    content: markdown,
    contentType: 'markdown',
  })
  made.push(editor)
  return editor
}

function harness(
  editor: Editor,
  breaks: number[],
  options: { insert?: 'applied' | 'refused'; frontMatter?: string } = {},
) {
  const header = { value: options.frontMatter ?? '' }
  const ctx = {
    editor,
    workingCopyId: 'wc',
    getGeneration: () => 0,
    getReadiness: () => 'ready',
    getRevision: () => 1,
    getFrontMatter: () => header.value,
    setFrontMatter: (next: string) => {
      header.value = next
      return true
    },
    insertSlideBreaks: (positions: number[]) =>
      options.insert === 'refused'
        ? 'refused'
        : insertSlideBreaks(editor, positions, editorExtensions),
    api: {
      ...chatMocks(),
      assistSlides: vi.fn(async () => ({
        turn_id: 't1',
        reply: 'Three sections.',
        breaks,
        slides: breaks.length + 1,
        base_revision: 1,
        charged: 'settled',
      })),
    },
  } as unknown as EditorSlotContext
  return { ctx, header, store: storeFor(editor) }
}

afterEach(() => {
  while (made.length) made.pop()?.destroy()
})

describe('splitting into slides', () => {
  it('reports accepted once on Accept and reports a rejection even when the breaks can no longer be applied', async () => {
    const editor = open(DOCUMENT)
    const { ctx, store } = harness(editor, [2])
    const report = vi.fn(async () => undefined)
    ctx.api.assistOutcome = report as unknown as typeof ctx.api.assistOutcome
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    store.accept(ctx)
    expect(report).toHaveBeenCalledTimes(1)
    expect(report).toHaveBeenCalledWith('wc', 't1', 'accepted', 0)

    const refused = harness(open(DOCUMENT), [2], { insert: 'refused' })
    const skipped = vi.fn(async () => undefined)
    refused.ctx.api.assistOutcome = skipped as unknown as typeof ctx.api.assistOutcome
    refused.store.sendSlides(refused.ctx)
    await waitFor(() => expect(refused.store.get().phase).toBe('slides'))
    refused.store.accept(refused.ctx)
    expect(refused.store.get().canApply).toBe(false)
    refused.store.reject(refused.ctx)
    expect(skipped).toHaveBeenCalledTimes(1)
    expect(skipped).toHaveBeenCalledWith('wc', 't1', 'rejected', 0)
  })

  it('records a typed summary of the proposal in the transcript instead of an empty proposal', async () => {
    const editor = open(DOCUMENT)
    const { ctx, store } = harness(editor, [2, 4])
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    const entry = store.get().transcript.at(-1)
    expect(entry?.proposal).toBe('3 slides, 2 page breaks')
    expect(entry?.turnId).toBe('t1')
    expect(entry?.outcome).toBe('open')
    expect(store.get().activeProposalTurnId).toBe('t1')
    expect(store.get().liveEntry).toBe(store.get().transcript.length - 1)
    store.accept(ctx)
    expect(store.get().transcript.at(-1)?.outcome).toBe('accepted')
  })

  it('marks the proposed breaks, Accept makes them one step and one Undo removes only the breaks', async () => {
    const editor = open(DOCUMENT)
    const before = serializeBody(editor)
    const { ctx, header, store } = harness(editor, [2, 4])
    store.sendSlides(ctx)
    expect(store.get().phase).toBe('pending')
    expect(store.get().startedAt).toBeGreaterThan(0)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    expect(slideBreaksShown(editor)).toBe(true)
    const starts: number[] = []
    editor.state.doc.forEach((_node, offset) => starts.push(offset))
    expect(slideBreakPositions(editor)).toEqual([starts[2], starts[4]])
    expect(serializeBody(editor)).toBe(before)

    store.accept(ctx)
    expect(store.get().phase).toBe('applied')
    expect(serializeBody(editor).match(/^---$/gm)).toHaveLength(2)
    expect(detectMode(header.value)).toBe('slides')
    expect(slideBreaksShown(editor)).toBe(false)

    editor.commands.undo()
    expect(serializeBody(editor)).toBe(before)
    expect(detectMode(header.value)).toBe('slides')
  })

  it('refuses to accept when the document changed after the request and touches nothing', async () => {
    const editor = open(DOCUMENT)
    const { ctx, header, store } = harness(editor, [2])
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    editor.commands.insertContentAt(editor.state.doc.content.size, '<p>late edit</p>')
    const typed = serializeBody(editor)
    expect(slideBreaksShown(editor)).toBe(false)

    store.accept(ctx)
    expect(store.get().canApply).toBe(false)
    expect(serializeBody(editor)).toBe(typed)
    expect(header.value).toBe('')
  })

  it('keeps the answer but refuses the breaks when the document changed while the model was working', async () => {
    const editor = open(DOCUMENT)
    const { ctx, store } = harness(editor, [2])
    ctx.api.assistSlides = vi.fn(async () => {
      editor.commands.insertContentAt(editor.state.doc.content.size, '<p>typed meanwhile</p>')
      return {
        turn_id: 't1',
        reply: 'x',
        breaks: [2],
        slides: 2,
        base_revision: 1,
        charged: 'settled' as const,
        saved: true,
        save_failed: false,
      }
    })
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    expect(store.get().canApply).toBe(false)
    expect(slideBreaksShown(editor)).toBe(false)
  })

  it('puts the previous header back when the breaks are refused', async () => {
    const editor = open(DOCUMENT)
    const before = serializeBody(editor)
    const { ctx, header, store } = harness(editor, [2], { insert: 'refused' })
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    store.accept(ctx)
    expect(header.value).toBe('')
    expect(serializeBody(editor)).toBe(before)
    expect(store.get().canApply).toBe(false)
  })

  it('applies nothing when the header cannot be switched to Slides', async () => {
    const editor = open(DOCUMENT)
    const before = serializeBody(editor)
    const odd = '---\n&anchor [broken\n---\n'
    const { ctx, header, store } = harness(editor, [2], { frontMatter: odd })
    store.sendSlides(ctx)
    await waitFor(() => expect(store.get().phase).toBe('slides'))
    store.accept(ctx)
    expect(header.value).toBe(odd)
    expect(serializeBody(editor)).toBe(before)
  })

  it('refuses breaks next to an existing rule or outside the document', () => {
    const editor = open('# A\n\ntext\n\n---\n\n# B\n\nmore\n')
    const starts: number[] = []
    editor.state.doc.forEach((_node, offset) => starts.push(offset))
    expect(insertSlideBreaks(editor, [starts[2] as number], editorExtensions)).toBe('refused')
    expect(insertSlideBreaks(editor, [starts[3] as number], editorExtensions)).toBe('refused')
    expect(insertSlideBreaks(editor, [0], editorExtensions)).toBe('refused')
    expect(insertSlideBreaks(editor, [2], editorExtensions)).toBe('refused')
    expect(insertSlideBreaks(editor, [starts[4] as number], editorExtensions)).toBe('applied')
  })

  it('sends only the type of images and opaque blocks and refuses an outline over the budget', () => {
    const editor = open(
      '# Title\n\n![alt text](data:image/png;base64,AAAA)\n\n<div>secret</div>\n\nBody\n',
    )
    const outline = buildOutline(editor.state.doc)
    expect(outline.ok).toBe(true)
    if (outline.ok) {
      expect(JSON.stringify(outline.blocks)).not.toContain('secret')
      expect(JSON.stringify(outline.blocks)).not.toContain('alt text')
      expect(outline.blocks.map((block) => block.type)).toEqual([
        'heading',
        'image',
        'html',
        'paragraph',
      ])
    }
    const long = open(Array.from({ length: 200 }, (_, i) => `Paragraph ${i} ž`).join('\n\n'))
    expect(buildOutline(long.state.doc).ok).toBe(false)
  })

  it('counts an excerpt of 120 emoji as 120 characters, as the server does', () => {
    const editor = open(`# Title\n\n${'😀'.repeat(150)}\n\nBody\n`)
    const outline = buildOutline(editor.state.doc)
    expect(outline.ok).toBe(true)
    if (outline.ok) {
      const lengths = outline.blocks.map((block) => Array.from(block.text).length)
      expect(Math.max(...lengths)).toBeLessThanOrEqual(120)
      expect(lengths[1]).toBeGreaterThan(0)
    }
  })
})
