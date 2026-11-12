import { Extension, type Editor } from '@tiptap/core'
import { Plugin, PluginKey, type Transaction } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { EditorSlotContext } from '../slots'
import { sliceKey } from '../transaction'

export type TargetKind = 'inline' | 'blocks'

export interface Target {
  id: string
  kind: TargetKind
  from: number
  to: number
  sliceKey: string
  generation: number
  valid: boolean
  gone: boolean
  markdown: string | null
}

type TargetMeta =
  | { type: 'set'; target: Target }
  | { type: 'fill'; id: string; markdown: string }
  | { type: 'clear' }

export const targetKey = new PluginKey<Target | null>('artifactAssistantTarget')

function proposalWidget(text: string): HTMLElement {
  const box = document.createElement('span')
  box.setAttribute('contenteditable', 'false')
  box.setAttribute('role', 'note')
  box.dataset.assistantProposal = 'true'
  box.style.cssText =
    'display:block;margin:4px 0;padding:6px 10px;white-space:pre-wrap;' +
    'background:var(--ds-primary-tint);color:var(--ds-text-primary);' +
    'border-radius:var(--ds-radius-md)'
  const label = document.createElement('span')
  label.style.cssText =
    'position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap'
  label.textContent = 'The struck-through text will be replaced by: '
  const body = document.createElement('span')
  body.textContent = text
  box.append(label, body)
  return box
}

function follow(target: Target, transaction: Transaction): Target {
  let { from, to, valid } = target
  let gone = target.gone
  for (const map of transaction.mapping.maps) {
    let overlap = false
    map.forEach((oldStart: number, oldEnd: number) => {
      if (oldStart < to && oldEnd > from) overlap = true
    })
    if (overlap) valid = false
    from = map.map(from, 1)
    to = map.map(to, -1)
  }
  if (from >= to) {
    valid = false
    gone = true
  }
  return { ...target, from, to, valid, gone }
}

export const AssistantTarget = Extension.create({
  name: 'artifactAssistantTarget',
  addProseMirrorPlugins() {
    return [
      new Plugin<Target | null>({
        key: targetKey,
        state: {
          init: () => null,
          apply(transaction, value) {
            const meta = transaction.getMeta(targetKey) as TargetMeta | undefined
            if (meta) {
              if (meta.type === 'clear') return null
              if (meta.type === 'set') return meta.target
              return value && value.id === meta.id ? { ...value, markdown: meta.markdown } : value
            }
            if (!value || !transaction.docChanged) return value
            return follow(value, transaction)
          },
        },
        props: {
          decorations(state) {
            const target = targetKey.getState(state)
            if (!target || !target.valid || target.from >= target.to) return null
            const marks: Decoration[] = [
              Decoration.inline(
                target.from,
                target.to,
                target.markdown === null
                  ? { style: 'background:var(--ds-state-selected-bg)' }
                  : { style: 'text-decoration:line-through;opacity:var(--ds-disabled-opacity)' },
              ),
            ]
            if (target.markdown !== null) {
              const text = target.markdown
              marks.push(
                Decoration.widget(target.to, () => proposalWidget(text), {
                  side: 1,
                  key: `assistant-${target.id}-${text}`,
                }),
              )
            }
            return DecorationSet.create(state.doc, marks)
          },
        },
      }),
    ]
  },
})

export function targetFresh(editor: Editor, target: Target): boolean {
  return (
    target.valid && !target.gone && sliceKey(editor, target.from, target.to) === target.sliceKey
  )
}

export function currentTarget(editor: Editor): Target | null {
  return editor.isDestroyed ? null : (targetKey.getState(editor.state) ?? null)
}

function dispatchMeta(editor: Editor, meta: TargetMeta): void {
  if (editor.isDestroyed) return
  editor.view.dispatch(editor.state.tr.setMeta(targetKey, meta).setMeta('addToHistory', false))
}

export function beginTarget(
  ctx: EditorSlotContext,
  input: { id: string; kind: TargetKind; from: number; to: number },
): void {
  dispatchMeta(ctx.editor, {
    type: 'set',
    target: {
      ...input,
      sliceKey: sliceKey(ctx.editor, input.from, input.to),
      generation: ctx.getGeneration(),
      valid: true,
      gone: false,
      markdown: null,
    },
  })
}

export function fillTarget(editor: Editor, id: string, markdown: string): void {
  dispatchMeta(editor, { type: 'fill', id, markdown })
}

export function clearTarget(editor: Editor): void {
  if (currentTarget(editor)) dispatchMeta(editor, { type: 'clear' })
}

export function fitsTarget(editor: Editor, kind: TargetKind, markdown: string): boolean {
  const parsed = editor.markdown?.parse(markdown)
  const blocks = parsed?.content ?? []
  if (blocks.length === 0) return false
  if (kind === 'inline') return blocks.length === 1 && blocks[0]?.type === 'paragraph'
  return true
}

const BLOCKING: ReadonlySet<EditorSlotContext['readiness']> = new Set([
  'conflict',
  'rebasing',
  'recovering',
  'locked',
])

export function acceptTarget(ctx: EditorSlotContext, id: string): 'applied' | 'refused' {
  const target = currentTarget(ctx.editor)
  if (!target || target.id !== id || !target.valid || target.markdown === null) return 'refused'
  if (target.generation !== ctx.getGeneration() || BLOCKING.has(ctx.getReadiness()))
    return 'refused'
  if (!fitsTarget(ctx.editor, target.kind, target.markdown)) return 'refused'
  const result = ctx.applyRange({
    from: target.from,
    to: target.to,
    markdown: target.markdown,
    expectedSliceKey: target.sliceKey,
  })
  if (result === 'applied') clearTarget(ctx.editor)
  return result
}
