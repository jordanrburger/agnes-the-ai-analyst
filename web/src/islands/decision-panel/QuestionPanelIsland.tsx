import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  ANSWER,
  CLEAR,
  OPEN,
  REOPEN,
  RESOLVED,
  SESSION_OPEN,
  asOpen,
  asResolved,
  requestIdOf,
  type AnswerDetail,
  type Decision,
  type OpenDetail,
} from './events'
import { QuestionPanel } from './QuestionPanel'
import { QuestionRecord, type RecordItem } from './QuestionRecord'

type Pending = OpenDetail & { sending: boolean }

type Settled = {
  requestId: string
  recordSlot: HTMLElement
  title: string
  items: RecordItem[]
  status?: string
}

const STATUS: Record<Decision, string | undefined> = {
  answered: undefined,
  dismissed: 'Skipped',
  timeout: 'Timed out',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
}

function askTitle(p: OpenDetail) {
  const n = p.questions.length
  return n > 1 ? `${p.brand} has ${n} questions` : `${p.brand} has a question`
}

function recordTitle(p: OpenDetail) {
  const n = p.questions.length
  return n > 1 ? `${p.brand} asked ${n} questions` : `${p.brand} asked a question`
}

function send(detail: AnswerDetail) {
  document.dispatchEvent(new CustomEvent(ANSWER, { detail }))
}

export function QuestionPanelIsland({ mount }: { mount: HTMLElement }) {
  const [pending, setPending] = useState<Pending[]>([])
  const [settled, setSettled] = useState<Settled[]>([])
  const pendingRef = useRef<Pending[]>([])
  const update = useCallback((change: (list: Pending[]) => Pending[]) => {
    pendingRef.current = change(pendingRef.current)
    setPending(pendingRef.current)
  }, [])

  useEffect(() => {
    const onOpen = (e: Event) => {
      const next = asOpen((e as CustomEvent).detail)
      if (!next) return
      update((list) =>
        list.some((p) => p.requestId === next.requestId)
          ? list.map((p) =>
              p.requestId === next.requestId ? { ...p, recordSlot: next.recordSlot } : p,
            )
          : [...list, { ...next, sending: false }],
      )
    }
    const onResolved = (e: Event) => {
      const done = asResolved((e as CustomEvent).detail)
      if (!done) return
      const p = pendingRef.current.find((x) => x.requestId === done.requestId)
      if (!p) return
      update((list) => list.filter((x) => x.requestId !== done.requestId))
      setSettled((s) => [
        ...s.filter((x) => x.requestId !== p.requestId),
        {
          requestId: p.requestId,
          recordSlot: p.recordSlot,
          title: recordTitle(p),
          items: p.questions.map((q) => ({
            header: q.header,
            question: q.question,
            answer: done.answers[q.question],
          })),
          status: STATUS[done.decision],
        },
      ])
    }
    const onReopen = (e: Event) => {
      const id = requestIdOf((e as CustomEvent).detail)
      if (!id) return
      update((list) => list.map((p) => (p.requestId === id ? { ...p, sending: false } : p)))
    }
    const onClear = () => {
      update(() => [])
      setSettled([])
    }
    document.addEventListener(OPEN, onOpen)
    document.addEventListener(RESOLVED, onResolved)
    document.addEventListener(REOPEN, onReopen)
    document.addEventListener(CLEAR, onClear)
    document.addEventListener(SESSION_OPEN, onClear)
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(OPEN, onOpen)
      document.removeEventListener(RESOLVED, onResolved)
      document.removeEventListener(REOPEN, onReopen)
      document.removeEventListener(CLEAR, onClear)
      document.removeEventListener(SESSION_OPEN, onClear)
    }
  }, [mount, update])

  const current = pending[0]
  const asking = current !== undefined && !current.sending

  useEffect(() => {
    if (asking) mount.dataset.open = '1'
    else delete mount.dataset.open
  }, [asking, mount])

  const markSending = (requestId: string) =>
    update((list) => list.map((p) => (p.requestId === requestId ? { ...p, sending: true } : p)))

  const submit = (p: Pending, answers: Record<string, string>) => {
    markSending(p.requestId)
    if (Object.keys(answers).length) send({ requestId: p.requestId, answers })
    else send({ requestId: p.requestId, dismissed: true })
  }

  const skip = (p: Pending) => {
    markSending(p.requestId)
    send({ requestId: p.requestId, dismissed: true })
  }

  return (
    <>
      {current && (
        <div className="question-panel-frame" hidden={current.sending}>
          <QuestionPanel
            key={current.requestId}
            title={askTitle(current)}
            brand={current.brand}
            questions={current.questions}
            onSubmit={(answers) => submit(current, answers)}
            onSkip={() => skip(current)}
          />
        </div>
      )}
      {settled.map((s) =>
        createPortal(
          <QuestionRecord title={s.title} items={s.items} status={s.status} />,
          s.recordSlot,
          s.requestId,
        ),
      )}
    </>
  )
}
