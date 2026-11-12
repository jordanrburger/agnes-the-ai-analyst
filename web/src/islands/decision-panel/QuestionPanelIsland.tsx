import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  ANSWER,
  CLEAR,
  OPEN,
  RECORDS_CLEAR,
  REOPEN,
  RESOLVED,
  SESSION_OPEN,
  asApprovalOpen,
  asApprovalResolved,
  asOpen,
  asResolved,
  isApprovalDetail,
  requestIdOf,
  type AnswerDetail,
  type ApprovalAnswerDetail,
  type ApprovalDecision,
  type ApprovalOpenDetail,
  type Decision,
  type OpenDetail,
} from './events'
import { ApprovalPanel } from './ApprovalPanel'
import { ApprovalRecord } from './ApprovalRecord'
import { QuestionPanel } from './QuestionPanel'
import { QuestionRecord, type RecordItem } from './QuestionRecord'

type Pending = ((OpenDetail & { kind?: 'question' }) | ApprovalOpenDetail) & { sending: boolean }

type Settled =
  | {
      kind?: 'question'
      requestId: string
      recordSlot: HTMLElement
      title: string
      items: RecordItem[]
      status?: string
    }
  | {
      kind: 'approval'
      requestId: string
      recordSlot: HTMLElement
      question: string
      decision: ApprovalDecision
    }

const STATUS: Record<Decision, string | undefined> = {
  answered: undefined,
  dismissed: 'Skipped',
  timeout: 'Timed out',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
}

const WAITING_PLACEHOLDER = {
  question: 'Pick an answer above…',
  approval: 'Pick an option above…',
}

function askTitle(p: OpenDetail) {
  const n = p.questions.length
  return n > 1 ? `${p.brand} has ${n} questions` : `${p.brand} has a question`
}

function recordTitle(p: OpenDetail) {
  const n = p.questions.length
  return n > 1 ? `${p.brand} asked ${n} questions` : `${p.brand} asked a question`
}

function send(detail: AnswerDetail | ApprovalAnswerDetail) {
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
      const detail = (e as CustomEvent).detail
      const next = isApprovalDetail(detail) ? asApprovalOpen(detail) : asOpen(detail)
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
      const detail = (e as CustomEvent).detail
      const id = requestIdOf(detail)
      const p = pendingRef.current.find((x) => x.requestId === id)
      if (!p) return
      if (p.kind === 'approval') {
        const outcome = asApprovalResolved(detail)
        if (!outcome) return
        update((list) => list.filter((x) => x.requestId !== p.requestId))
        setSettled((s) => [
          ...s.filter((x) => x.requestId !== p.requestId),
          {
            kind: 'approval',
            requestId: p.requestId,
            recordSlot: p.recordSlot,
            question: p.question,
            decision: outcome.decision,
          },
        ])
        return
      }
      const done = asResolved(detail)
      if (!done) return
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
    const onRecordsClear = () => setSettled([])
    const onClear = () => {
      update(() => [])
      setSettled([])
    }
    document.addEventListener(OPEN, onOpen)
    document.addEventListener(RESOLVED, onResolved)
    document.addEventListener(REOPEN, onReopen)
    document.addEventListener(CLEAR, onClear)
    document.addEventListener(RECORDS_CLEAR, onRecordsClear)
    document.addEventListener(SESSION_OPEN, onClear)
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(OPEN, onOpen)
      document.removeEventListener(RESOLVED, onResolved)
      document.removeEventListener(REOPEN, onReopen)
      document.removeEventListener(CLEAR, onClear)
      document.removeEventListener(RECORDS_CLEAR, onRecordsClear)
      document.removeEventListener(SESSION_OPEN, onClear)
    }
  }, [mount, update])

  const current = pending[0]
  const asking = current !== undefined && !current.sending

  useEffect(() => {
    if (asking) mount.dataset.open = '1'
    else delete mount.dataset.open
  }, [asking, mount])

  const waitingFor = !asking ? null : current.kind === 'approval' ? 'approval' : 'question'

  useEffect(() => {
    const input = document.getElementById('chat-input')
    if (!waitingFor || !(input instanceof HTMLTextAreaElement)) return
    const text = WAITING_PLACEHOLDER[waitingFor]
    const saved = input.placeholder
    input.dataset.decisionPlaceholderSaved = saved
    input.placeholder = text
    return () => {
      const restore = input.dataset.decisionPlaceholderSaved ?? saved
      delete input.dataset.decisionPlaceholderSaved
      if (input.placeholder === text) input.placeholder = restore
    }
  }, [waitingFor])

  const markSending = (requestId: string) =>
    update((list) => list.map((p) => (p.requestId === requestId ? { ...p, sending: true } : p)))

  const submit = (p: Pending, answers: Record<string, string>) => {
    markSending(p.requestId)
    if (Object.keys(answers).length) send({ requestId: p.requestId, answers })
    else send({ requestId: p.requestId, dismissed: true })
  }

  const decide = (p: Pending, decision: 'allow' | 'deny') => {
    markSending(p.requestId)
    send({ requestId: p.requestId, kind: 'approval', decision })
  }

  const skip = (p: Pending) => {
    markSending(p.requestId)
    send({ requestId: p.requestId, dismissed: true })
  }

  const announcement = !asking
    ? ''
    : current.kind === 'approval'
      ? `${current.brand} needs your OK: ${current.question}`
      : `${askTitle(current)}: ${current.questions[0].question}`

  return (
    <>
      <div className="decision-panel__announce" role="status" aria-live="polite">
        {announcement}
      </div>
      {current && (
        <div className="question-panel-frame" hidden={current.sending}>
          {current.kind === 'approval' ? (
            <ApprovalPanel
              key={current.requestId}
              approval={current}
              onDecide={(decision) => decide(current, decision)}
            />
          ) : (
            <QuestionPanel
              key={current.requestId}
              title={askTitle(current)}
              brand={current.brand}
              questions={current.questions}
              onSubmit={(answers) => submit(current, answers)}
              onSkip={() => skip(current)}
            />
          )}
        </div>
      )}
      {settled.map((s) =>
        createPortal(
          s.kind === 'approval' ? (
            <ApprovalRecord question={s.question} decision={s.decision} />
          ) : (
            <QuestionRecord title={s.title} items={s.items} status={s.status} />
          ),
          s.recordSlot,
          s.requestId,
        ),
      )}
    </>
  )
}
