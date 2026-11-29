import { AppLink } from '../../patterns'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import type { LibraryPage } from './types'

export function destinationSubtitle(data: LibraryPage | undefined): ReactNode {
  if (!data) return undefined
  const received = data.destination?.received_items
  if (received === null || received === undefined) return data.lede
  return (
    <>
      {data.lede} <AppLink href="/memory/items">Company memory I get ({received})</AppLink>
    </>
  )
}

export function destinationEmpty(
  data: LibraryPage | undefined,
  emptyLibrary: boolean,
  isAdmin: boolean,
  headerAction: boolean,
): ReactNode | null {
  const empty = data?.destination?.empty
  if (!empty || !emptyLibrary || data.load_errors.length > 0) return null
  const actions = headerAction
    ? []
    : empty.actions.filter((action) => !action.admin_only || isAdmin)
  return (
    <>
      {empty.title}. {isAdmin && empty.body_admin ? empty.body_admin : empty.body}
      {actions.length > 0 && (
        <span className="tw:mt-2 tw:flex tw:flex-wrap tw:justify-center tw:gap-2">
          {actions.map((action, index) => (
            <Button key={action.href} asChild variant={index === 0 ? 'primary' : 'secondary'}>
              <AppLink href={action.href}>{action.label}</AppLink>
            </Button>
          ))}
        </span>
      )}
    </>
  )
}
