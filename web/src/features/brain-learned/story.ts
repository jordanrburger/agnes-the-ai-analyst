import type { DeltaChipProps } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { Learned } from './api'

export function joinWords(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

export const CUT_NOTE =
  'There were more changes than the page reads, so these counts are at least this many.'

export function storyLine(data: Learned, brand: string): string {
  const { week } = data
  const parts: string[] = []
  const floor = data.events_cut ? ` ${CUT_NOTE}` : ''
  if (week.learned) parts.push(`learned ${pluralize(week.learned, 'fact')}`)
  if (week.changed) parts.push(`corrected ${week.changed}`)
  if (week.removed) parts.push(`dropped ${week.removed}`)
  if (parts.length === 0)
    return data.events_cut
      ? 'The Brain counted nothing new this week, but there were more changes than the page reads, so some may be missing.'
      : 'The Brain learned nothing new this week.'
  const from = week.people ? ` from ${pluralize(week.people, 'person', 'people')}` : ''
  const refused = week.refused ? ` ${brand} refused ${pluralize(week.refused, 'statement')}.` : ''
  return `This week ${brand} ${parts[0]}${from}${parts.length > 1 ? `, ${joinWords(parts.slice(1))}` : ''}.${refused}${floor}`
}

export function storyFollow(data: Learned): string | null {
  const open = data.week.contradictions_open
  const top = data.contradictions[0]
  if (!open || !top) return null
  return `${pluralize(open, 'contradiction waits', 'contradictions wait')} for people. The one most people are behind: ${top.question}`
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

interface Reach {
  people?: number
  conversations?: number
  wordings?: number
  used_in?: number
}

export function reachMeta(reach: Reach): string {
  const parts: string[] = []
  if (reach.people) parts.push(pluralize(reach.people, 'person', 'people'))
  if (reach.conversations) parts.push(pluralize(reach.conversations, 'conversation'))
  if (reach.wordings && reach.wordings > 1) parts.push(`asked ${reach.wordings} different ways`)
  if (reach.used_in) parts.push(`used in ${pluralize(reach.used_in, 'answer')} this week`)
  return parts.join(' · ')
}
