import { useEffect, useState } from 'react'
import type { QuestionAnswers } from '@keboola/design'

export interface QuestionDraft {
  current: number
  selections: QuestionAnswers['selections']
  typed: QuestionAnswers['customAnswers']
}

const EMPTY: QuestionDraft = { current: 1, selections: {}, typed: {} }

const storageKey = (requestId: string) => `agnes-chat-question:${requestId}`

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const read = (requestId: string | undefined): QuestionDraft => {
  if (!requestId) return EMPTY
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(storageKey(requestId)) ?? 'null')
    if (!isRecord(saved) || !isRecord(saved.selections) || !isRecord(saved.typed)) return EMPTY
    return {
      current: typeof saved.current === 'number' && saved.current >= 1 ? saved.current : 1,
      selections: saved.selections as QuestionDraft['selections'],
      typed: saved.typed as QuestionDraft['typed'],
    }
  } catch {
    return EMPTY
  }
}

const write = (requestId: string, draft: QuestionDraft) => {
  try {
    const started =
      draft.current > 1 ||
      Object.values(draft.selections).some((ids) => ids.length > 0) ||
      Object.values(draft.typed).some((text) => text.trim() !== '')
    if (started) sessionStorage.setItem(storageKey(requestId), JSON.stringify(draft))
    else sessionStorage.removeItem(storageKey(requestId))
  } catch {
    return
  }
}

export const forgetQuestionDraft = (requestId: string | undefined) => {
  if (!requestId) return
  try {
    sessionStorage.removeItem(storageKey(requestId))
  } catch {
    return
  }
}

export const useQuestionDraft = (requestId: string | undefined, steps: number) => {
  const [draft, setDraft] = useState(() => {
    const saved = read(requestId)
    return saved.current > steps ? { ...saved, current: steps } : saved
  })
  useEffect(() => {
    if (requestId) write(requestId, draft)
  }, [requestId, draft])
  return [draft, setDraft] as const
}
