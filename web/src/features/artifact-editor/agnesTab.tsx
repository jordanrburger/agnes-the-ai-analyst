import type { Editor } from '@tiptap/core'
import { ButtonInline } from '@keboola/design'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { useAgnesPanel, type AgnesPassage } from '../agnes-panel/panel'
import { AnswerEdits, useWorkingCopy } from '../agnes-panel/workingCopy'
import { useAgnesHold, type AgnesHoldLink } from './agnesHold'

export const QUICK_PROMPTS = {
  rewrite: 'Rewrite this passage so it reads better.',
  shorten: 'Shorten this passage.',
  formal: 'Make this passage more formal.',
} as const

export function passageOf(editor: Editor): AgnesPassage | null {
  const { from, to, empty } = editor.state.selection
  if (empty) return null
  const doc = editor.state.doc
  const exact = doc.textBetween(from, to, '\n').trim()
  if (!exact || exact.length > 2000) return null
  return {
    exact,
    prefix: doc.textBetween(Math.max(0, from - 64), from, '\n').slice(-64),
    suffix: doc.textBetween(to, Math.min(doc.content.size, to + 64), '\n').slice(0, 64),
  }
}

export function useEditorAgnes(
  client: ApiClient,
  {
    on,
    artifactId,
    version,
    brand,
    moreTools,
    link,
  }: {
    on: boolean
    artifactId: string | null
    version: number | null
    brand: string
    moreTools: boolean
    link: { current: AgnesHoldLink }
  },
) {
  const id = artifactId ?? ''
  const wc = useWorkingCopy(client, id, on && artifactId !== null)
  const [passage, setPassage] = useState<AgnesPassage | null>(null)
  const [more, setMore] = useState(false)
  const hold = useAgnesHold(link, brand)
  const agnes = useAgnesPanel(client, {
    id,
    on: on && artifactId !== null,
    active: on,
    brand,
    ideas: [],
    version,
    editing: true,
    copyBase: version,
    copyRow: hold.note ? <Note tone="warn">{hold.note}</Note> : undefined,
    passage,
    onClearPassage: () => setPassage(null),
    answerExtra: (answer) => (
      <AnswerEdits
        answer={answer}
        copy={wc.kept}
        client={wc.client}
        brand={brand}
        onRestored={() => void wc.query.refetch()}
        hold={hold.around}
      />
    ),
    onTurnDone: () => void wc.query.refetch(),
    onTool: hold.onTool,
    beforeAsk: hold.beforeAsk,
    held: hold.held,
    footerExtra: moreTools ? (
      <ButtonInline onClick={() => setMore(true)}>Classic assistant</ButtonInline>
    ) : undefined,
  })
  const { observe } = hold
  const answer = agnes.thread.answer
  useEffect(() => observe(answer), [observe, answer])
  return {
    on: agnes.on,
    panel: agnes.panel,
    held: hold.held,
    busy: agnes.busy,
    more: more && moreTools,
    back: () => setMore(false),
    send: (question: string, about: AgnesPassage | null) => {
      setMore(false)
      return agnes.send(question, about)
    },
    open: (about: AgnesPassage | null) => {
      setMore(false)
      setPassage(about)
      agnes.focus()
    },
  }
}

export type EditorAgnes = ReturnType<typeof useEditorAgnes>
