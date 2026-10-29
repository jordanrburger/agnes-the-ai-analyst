import type { ChannelMember } from '../../channels/api'
import { foldText, localPart, matchesTerms } from './mentions'

export const FILTER_AFTER = 6

export interface MemberRow {
  member: ChannelMember
  name: string
  own: boolean
  search: string
}

export const memberName = (member: ChannelMember): string =>
  member.name || localPart(member.email) || 'Member'

export const memberRows = (
  members: readonly ChannelMember[],
  viewerId: string | null,
): MemberRow[] => {
  const rows = members.map((member): MemberRow => {
    const own = member.user_id === viewerId
    const name = own ? 'You' : memberName(member)
    return {
      member,
      name,
      own,
      search: foldText(`${name} ${memberName(member)} ${member.email || ''} ${member.role || ''}`),
    }
  })
  return [...rows].sort((a, b) => Number(b.own) - Number(a.own))
}

export const membersLabel = (rows: readonly MemberRow[]): string => {
  if (rows.length <= 1) return 'Only you so far'
  const names = rows.map((r) => r.name)
  const more = names.length > 3 ? ` +${names.length - 3}` : ''
  return `${names.slice(0, 3).join(', ')}${more} · ${names.length} people`
}

export const membersAriaLabel = (rows: readonly MemberRow[]): string =>
  `People in this channel: ${rows.map((r) => r.name).join(', ')}`

export const rowTitle = (row: MemberRow): string =>
  row.own ? `You (${memberName(row.member)})` : row.name

export const rowDetail = (row: MemberRow): string =>
  [row.member.email, row.member.role].filter(Boolean).join(' · ')

export const filterRows = (rows: readonly MemberRow[], query: string): MemberRow[] =>
  rows.filter((row) => matchesTerms(row.search, query))
