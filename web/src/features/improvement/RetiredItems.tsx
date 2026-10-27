import { Fragment } from 'react'
import { AppLink } from '../../patterns'
import { itemPath } from './paths'
import type { ProposalSummary } from './types'

type RetiredItem = NonNullable<ProposalSummary['effects']>['retires'][number]

export function RetiredItems({ items }: { items: readonly RetiredItem[] }) {
  return (
    <>
      {items.map((item, index) => (
        <Fragment key={item.id ?? `hidden-${index}`}>
          {index > 0 && ', '}
          {item.id && item.title ? (
            <AppLink href={itemPath(item.id)}>{item.title}</AppLink>
          ) : (
            'an item outside your domains'
          )}
        </Fragment>
      ))}
    </>
  )
}
