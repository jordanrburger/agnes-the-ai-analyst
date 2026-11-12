import { AppLink } from '../../patterns/AppLink'
import { Button, Tooltip } from '@keboola/design'
import type { MouseEvent, ReactNode } from 'react'
import type { NotificationItem } from './api'

const ICON_STYLE = { color: 'var(--ds-text-muted)' } as const

export function PageLink({
  item,
  href,
  primary,
  onOpenPage,
  onMarkRead,
  children,
  iconOnly = false,
}: {
  item: NotificationItem
  href: string
  primary: boolean
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  children: ReactNode
  iconOnly?: boolean
}) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      onMarkRead(item)
      return
    }
    event.preventDefault()
    onOpenPage(item, href)
  }
  if (iconOnly)
    return (
      <Tooltip tooltip="Open full page" triggerAsChild>
        <Button asChild variant="invisible" size="icon-sm" style={ICON_STYLE}>
          <AppLink href={href} onClick={onClick} aria-label="Open full page">
            {children}
          </AppLink>
        </Button>
      </Tooltip>
    )
  return (
    <Button asChild variant={primary ? 'primary' : 'secondary'} size="small">
      <AppLink href={href} onClick={onClick}>
        {children}
      </AppLink>
    </Button>
  )
}
