import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { chatHref, type PageHeaderProps } from '../../patterns'
import type { DataPackageDetail } from './types'

export interface HeaderActionsProps {
  pkg: DataPackageDetail
  canChat: boolean
  brand: string
  isAdmin: boolean
  pending: boolean
  onSubscribe: () => void
  onUnsubscribe: () => void
}

export type HeaderSlots = Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction' | 'menu'>

export function headerActions({
  pkg,
  canChat,
  brand,
  isAdmin,
  pending,
  onSubscribe,
  onUnsubscribe,
}: HeaderActionsProps): HeaderSlots {
  const ask = `Tell me about the ${pkg.name} data package — what can I analyze with it?`
  const optional = pkg.effective_requirement !== 'required'
  return {
    secondaryAction:
      canChat && pkg.tables.length > 0 ? (
        <Button asChild variant="secondary">
          <AppLink className="page-header__action-button" href={chatHref(ask)}>
            <SparklesIcon className="tw:size-4" aria-hidden="true" />
            Ask {brand}
          </AppLink>
        </Button>
      ) : undefined,
    primaryAction: !optional ? undefined : pkg.materialized ? (
      <Button type="button" variant="secondary" disabled={pending} onClick={onUnsubscribe}>
        Remove local copy
      </Button>
    ) : pkg.deliverable ? (
      <Button type="button" variant="primary" disabled={pending} onClick={onSubscribe}>
        Download locally
      </Button>
    ) : undefined,
    menu: isAdmin
      ? [{ label: 'Manage in Admin', href: `/admin/data-packages/${encodeURIComponent(pkg.id)}` }]
      : undefined,
  }
}
