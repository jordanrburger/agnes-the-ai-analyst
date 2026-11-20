import { Extension } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

export interface QuoteSelector {
  exact: string
  prefix?: string
  suffix?: string
}

export interface Located {
  from: number
  to: number
}

export interface Flat {
  text: string
  at: number[]
}

export function flatten(doc: PmNode): Flat {
  let text = ''
  const at: number[] = []
  let gap = true
  doc.descendants((node, pos) => {
    if (node.isText) {
      for (let i = 0; i < node.text!.length; i += 1) {
        const char = node.text![i] ?? ''
        if (/\s/.test(char)) {
          if (!gap) {
            text += ' '
            at.push(pos + i)
            gap = true
          }
        } else {
          text += char
          at.push(pos + i)
          gap = false
        }
      }
      return false
    }
    if (node.isBlock || node.type.name === 'hardBreak') {
      if (!gap) {
        text += ' '
        at.push(pos)
        gap = true
      }
    }
    return true
  })
  return { text, at }
}

function squash(value: string): string {
  return value.replace(/\s+/g, ' ').trim()
}

function commonTail(a: string, b: string): number {
  let n = 0
  while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n += 1
  return n
}

function commonHead(a: string, b: string): number {
  let n = 0
  while (n < a.length && n < b.length && a[n] === b[n]) n += 1
  return n
}

export function locateQuote(doc: PmNode, selector: QuoteSelector): Located | null {
  const exact = squash(selector.exact)
  if (!exact) return null
  const { text, at } = flatten(doc)
  const prefix = squash(selector.prefix ?? '')
  const suffix = squash(selector.suffix ?? '')
  const hits: number[] = []
  for (let from = text.indexOf(exact); from >= 0; from = text.indexOf(exact, from + 1)) {
    hits.push(from)
  }
  if (hits.length === 0) return null
  let best = hits[0] ?? 0
  if (hits.length > 1) {
    let bestScore = -1
    let tie = false
    for (const hit of hits) {
      const score =
        commonTail(text.slice(Math.max(0, hit - prefix.length), hit), prefix) +
        commonHead(text.slice(hit + exact.length, hit + exact.length + suffix.length), suffix)
      if (score > bestScore) {
        bestScore = score
        best = hit
        tie = false
      } else if (score === bestScore) {
        tie = true
      }
    }
    if (tie) return null
  }
  const first = at[best]
  const last = at[best + exact.length - 1]
  if (first === undefined || last === undefined) return null
  return { from: first, to: last + 1 }
}

export function caretAt(
  doc: PmNode,
  selector: QuoteSelector & { edge?: 'start' | 'end' },
): number | null {
  const found = locateQuote(doc, selector)
  if (!found) return null
  const spaced = (from: number, to: number) =>
    from >= 0 && to <= doc.content.size && /^\s$/.test(doc.textBetween(from, to))
  if (selector.edge === 'end') {
    const trailing = /\s$/.test(selector.exact) && spaced(found.to, found.to + 1)
    return trailing ? found.to + 1 : found.to
  }
  const leading = /^\s/.test(selector.exact) && spaced(found.from - 1, found.from)
  return leading ? found.from - 1 : found.from
}

export const quoteHighlightKey = new PluginKey<Located | null>('artifactQuoteHighlight')

export const QuoteHighlight = Extension.create({
  name: 'quoteHighlight',

  addProseMirrorPlugins() {
    return [
      new Plugin<Located | null>({
        key: quoteHighlightKey,
        state: {
          init: () => null,
          apply(tr, value) {
            const meta = tr.getMeta(quoteHighlightKey) as Located | null | undefined
            if (meta !== undefined) return meta
            if (tr.docChanged) return null
            return value
          },
        },
        props: {
          decorations(state) {
            const range = quoteHighlightKey.getState(state)
            if (!range) return null
            return DecorationSet.create(state.doc, [
              Decoration.inline(range.from, range.to, {
                style:
                  'background:var(--ds-accent-warn-bg);box-shadow:0 0 0 2px var(--ds-accent-warn-bg);border-radius:2px',
              }),
            ])
          },
        },
      }),
    ]
  },
})

export interface CommentMark extends Located {
  id: string
}

interface CommentMarksState {
  marks: CommentMark[]
  active: string | null
}

export const commentMarksKey = new PluginKey<CommentMarksState>('artifactCommentMarks')

const MARK_STYLE = 'background:var(--ds-accent-warn-bg);border-radius:2px;cursor:pointer'
const ACTIVE_STYLE =
  'background:var(--ds-accent-warn-bg);border-bottom:2px solid var(--ds-accent-warn-line);box-shadow:0 0 0 2px var(--ds-accent-warn-bg);border-radius:2px;cursor:pointer'

export const CommentMarks = Extension.create<
  Record<string, never>,
  { onOpen: ((id: string) => void) | null }
>({
  name: 'commentMarks',

  addStorage() {
    return { onOpen: null }
  },

  addProseMirrorPlugins() {
    const storage = this.storage
    return [
      new Plugin<CommentMarksState>({
        key: commentMarksKey,
        state: {
          init: () => ({ marks: [], active: null }),
          apply(tr, value) {
            const meta = tr.getMeta(commentMarksKey) as CommentMarksState | undefined
            if (meta !== undefined) return meta
            if (!tr.docChanged || value.marks.length === 0) return value
            const marks = value.marks
              .map((mark) => ({
                ...mark,
                from: tr.mapping.map(mark.from, 1),
                to: tr.mapping.map(mark.to, -1),
              }))
              .filter((mark) => mark.to > mark.from)
            return { ...value, marks }
          },
        },
        props: {
          decorations(state) {
            const value = commentMarksKey.getState(state)
            if (!value || value.marks.length === 0) return null
            return DecorationSet.create(
              state.doc,
              value.marks.map((mark) =>
                Decoration.inline(mark.from, mark.to, {
                  'data-comment-id': mark.id,
                  style: mark.id === value.active ? ACTIVE_STYLE : MARK_STYLE,
                }),
              ),
            )
          },
          handleClick(_view, _pos, event) {
            const target = event.target instanceof Element ? event.target : null
            const id = target?.closest('[data-comment-id]')?.getAttribute('data-comment-id')
            if (!id || !storage.onOpen) return false
            storage.onOpen(id)
            return false
          },
        },
      }),
    ]
  },
})
