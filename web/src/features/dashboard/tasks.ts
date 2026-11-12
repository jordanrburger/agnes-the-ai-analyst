import { toDate } from '../../patterns'
import type { DayItem, TaskStage } from './dayModel'
import { taskFact, type TaskFactKind } from './rowFacts'

export type Task = Extract<DayItem, { kind: 'task' }>

export const STAGE_WORD: Record<TaskStage, string> = {
  backlog: 'Backlog',
  triage: 'Triage',
  todo: 'To do',
  in_progress: 'In progress',
  in_review: 'In review',
  blocked: 'Blocked',
}

export const PRIORITY_WORD: Record<number, string> = { 1: 'Urgent', 2: 'High' }

export function stageWord(task: Task): string {
  return task.stageName ?? STAGE_WORD[task.stage]
}

export type TaskSectionKey = 'move' | 'review'

export interface TaskSection {
  key: TaskSectionKey
  title: string
  items: Task[]
}

const STAGE_RANK: Record<TaskStage, number> = {
  blocked: 0,
  in_progress: 1,
  triage: 2,
  todo: 3,
  in_review: 4,
  backlog: 5,
}

const URGENCY: Record<TaskFactKind, number> = {
  blocked: 0,
  overdue: 1,
  'due-today': 2,
  meeting: 3,
  quiet: 4,
}

const urgency = (task: Task, now: Date) => URGENCY[taskFact(task, now)?.kind ?? 'quiet']

const updated = (task: Task) => toDate(task.updatedAt)?.getTime() ?? 0

export function taskSections(items: DayItem[], now: Date = new Date()): TaskSection[] {
  const tasks = items.filter((item): item is Task => item.kind === 'task')
  const move = tasks
    .filter((task) => task.stage !== 'in_review' && task.stage !== 'backlog')
    .sort(
      (a, b) =>
        urgency(a, now) - urgency(b, now) ||
        STAGE_RANK[a.stage] - STAGE_RANK[b.stage] ||
        (a.priority ?? 5) - (b.priority ?? 5) ||
        updated(b) - updated(a),
    )
  const review = tasks
    .filter((task) => task.stage === 'in_review')
    .sort((a, b) => updated(a) - updated(b))
  return [
    { key: 'move' as const, title: 'Your move', items: move },
    { key: 'review' as const, title: 'Waiting on review', items: review },
  ].filter((section) => section.items.length > 0)
}
