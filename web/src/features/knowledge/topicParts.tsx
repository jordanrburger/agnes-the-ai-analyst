import type { StatusTone } from '../../patterns'
import type { Topic } from './topics'

export function topicMark(t: Pick<Topic, 'state' | 'disagreements'>): {
  tone: StatusTone
  label: string
} | null {
  switch (t.state) {
    case 'conflict':
      return { tone: 'failed', label: t.disagreements.length > 0 ? 'Disagreement' : 'Conflict' }
    case 'waiting':
      return { tone: 'paused', label: 'Waiting' }
    case 'agreed':
      return { tone: 'ready', label: 'Agreed' }
    default:
      return { tone: 'draft', label: 'Not reviewed' }
  }
}
