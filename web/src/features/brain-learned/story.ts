import type { DeltaChipProps } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { Learned } from './api'

export function joinWords(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

export function storyLine(data: Learned): string {
  const { week } = data
  const parts: string[] = []
  if (week.learned) parts.push(`learned ${pluralize(week.learned, 'fact')}`)
  if (week.changed) parts.push(`corrected ${week.changed}`)
  if (week.removed) parts.push(`dropped ${week.removed}`)
  if (parts.length === 0) return 'The Brain learned nothing new this week.'
  const from = week.people ? ` from ${pluralize(week.people, 'person', 'people')}` : ''
  const refused = week.refused ? ` Agnes refused ${pluralize(week.refused, 'statement')}.` : ''
  return `This week Agnes ${parts[0]}${from}${parts.length > 1 ? `, ${joinWords(parts.slice(1))}` : ''}.${refused}`
}

export function storyFollow(data: Learned): string | null {
  const open = (data.week.questions_open ?? 0) + data.week.contradictions_open
  const top = data.hot[0]
  if (!open || !top) return null
  return `${pluralize(open, 'thing waits', 'things wait')} for a decision. The one most people run into: ${top.title}`
}

export function delta(now: number, before: number): DeltaChipProps | undefined {
  if (!now && !before) return undefined
  if (!before) return { movement: 'up', tone: 'good', text: 'New this week', short: 'New' }
  const change = Math.round(((now - before) / before) * 100)
  if (change === 0) return { movement: 'flat', text: 'Same as last week', short: '0%' }
  return {
    movement: change > 0 ? 'up' : 'down',
    tone: change > 0 ? 'good' : 'neutral',
    text: `${change > 0 ? '+' : ''}${change}% on last week`,
    short: `${change > 0 ? '+' : ''}${change}%`,
  }
}

export function hotMeta(hot: Learned['hot'][number]): string {
  const parts: string[] = []
  if (hot.people) parts.push(`${pluralize(hot.people, 'person', 'people')}`)
  if (hot.conversations) parts.push(pluralize(hot.conversations, 'conversation'))
  if (hot.wordings > 1) parts.push(`asked ${hot.wordings} different ways`)
  if (hot.used_in) parts.push(`used in ${pluralize(hot.used_in, 'answer')} this week`)
  return parts.join(' · ')
}
