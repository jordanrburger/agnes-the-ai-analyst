import type { PendingView } from './viewState'

export const MAX_STATE = 1200
const LINE = /^\[Your view of “([^”\n]{1,120})”: ([^\n]{1,1200})\]\n\n/

const oneLine = (text: string) => text.replace(/\s+/g, ' ').replace(/[[\]]/g, '').trim()

export const withViewContext = (text: string, view: PendingView | null): string => {
  if (!view) return text
  const title =
    oneLine(view.title)
      .replace(/[“”]/g, '"')
      .slice(0, 120) || 'the view'
  const state = oneLine(view.state).slice(0, MAX_STATE)
  return state ? `[Your view of “${title}”: ${state}]\n\n${text}` : text
}

export interface SplitView {
  view: { title: string; state: string }
  question: string
}

export const splitViewContext = (text: string): SplitView | null => {
  const hit = LINE.exec(text)
  if (!hit) return null
  const question = text.slice(hit[0].length)
  if (!question.trim()) return null
  return { view: { title: hit[1] ?? '', state: hit[2] ?? '' }, question }
}
