import { Fragment } from 'react'
import { AppLink } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'

export interface SpaceRef {
  id: string
  title: string
}

export const spaceHref = (id: string) => `/artifacts/${encodeURIComponent(id)}`

export function artifactCount(count: number, locked = 0): string {
  if (count === 0) return 'No artifacts yet'
  if (locked === 0) return pluralize(count, 'artifact')
  if (locked >= count) return `${pluralize(count, 'artifact')} you can’t open`
  return `${pluralize(count, 'artifact')} · ${locked} you can’t open`
}

export function lockedNote(visible: number, locked: number): string {
  return `${pluralize(locked, visible > 0 ? 'more artifact' : 'artifact')} in this space you can’t open.`
}

export function InSpaces({
  spaces,
  locked = 0,
  href = (space) => spaceHref(space.id),
}: {
  spaces: readonly SpaceRef[]
  locked?: number
  href?: (space: SpaceRef) => string
}) {
  const parts = [
    ...spaces.map((space) => (
      <AppLink key={space.id} href={href(space)}>
        {space.title || 'Untitled space'}
      </AppLink>
    )),
    ...(locked > 0
      ? [<Fragment key="locked">{`${pluralize(locked, 'space')} you can’t open`}</Fragment>]
      : []),
  ]
  if (parts.length === 0) return null
  return (
    <span>
      In{' '}
      {parts.map((part, index) => (
        <Fragment key={index}>
          {index > 0 && (index === parts.length - 1 ? ' and ' : ', ')}
          {part}
        </Fragment>
      ))}
    </span>
  )
}
