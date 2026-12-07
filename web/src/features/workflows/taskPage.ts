import type { WorkflowTask } from './types'

export function taskSectionTitle(task: WorkflowTask): string {
  if (task.state === 'delivered') return 'Message'
  if (task.state === 'open' && !task.can_answer) return 'Question'
  if (task.state === 'answered' && task.escalation) return 'Answer'
  return 'Your answer'
}
