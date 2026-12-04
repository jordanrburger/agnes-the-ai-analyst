import { pluralize } from '../../patterns/pluralize'
import { artifactCount, type SpaceRef } from './InSpaces'

const NAMED = 3

interface Listing<T> {
  data: readonly T[]
  locked_count: number
}

const namesOf = (spaces: readonly SpaceRef[], locked: number): string => {
  const titles = spaces.map((space) => space.title || 'Untitled space')
  const shown = titles.slice(0, NAMED)
  const hidden = titles.length - shown.length
  return [
    ...shown,
    ...(hidden > 0 ? [`${hidden} more`] : []),
    ...(locked > 0 ? [`${locked} you can’t open`] : []),
  ].join(', ')
}

const parentsSummary = ({ data, locked_count }: Listing<SpaceRef>): string | null => {
  const total = data.length + locked_count
  return total === 0 ? null : `In ${pluralize(total, 'space')}: ${namesOf(data, locked_count)}`
}

const membersSummary = ({ data, locked_count }: Listing<unknown>): string => {
  const total = data.length + locked_count
  return total === 0 ? 'no artifacts yet' : artifactCount(total, locked_count)
}

export const spaceSummary = (
  parents: Listing<SpaceRef>,
  members: Listing<unknown> | null,
): string => {
  const inSpaces = parentsSummary(parents)
  const parts = [members ? `A space · ${membersSummary(members)}` : null, inSpaces].filter(
    (part): part is string => part !== null,
  )
  return parts.length > 0 ? parts.join(' · ') : 'Not in any space'
}
