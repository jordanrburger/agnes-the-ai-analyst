import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { AppLink, chatHref, type PageHeaderProps } from '../../patterns'
import type { MemoryDomain } from './types'
import { askPrompt, KEEP_LOCAL } from './words'

export interface MemoryHeaderContext {
  canChat: boolean
  brand: string
  pending: boolean
  onKeep: () => void
  onRemove: () => void
}

export const headerActions = (
  domain: MemoryDomain,
  ctx: MemoryHeaderContext,
): Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction' | 'menu'> => ({
  primaryAction: domain.in_stack ? undefined : (
    <Button type="button" disabled={ctx.pending} onClick={ctx.onKeep}>
      {KEEP_LOCAL}
    </Button>
  ),
  secondaryAction: ctx.canChat ? (
    <Button asChild variant="secondary">
      <AppLink className="page-header__action-button" href={chatHref(askPrompt(domain))}>
        <SparklesIcon className="tw:size-4" aria-hidden="true" />
        Ask {ctx.brand}
      </AppLink>
    </Button>
  ) : undefined,
  menu:
    domain.in_stack && domain.requirement !== 'required'
      ? [{ label: 'Remove local copy', danger: true, onSelect: ctx.onRemove }]
      : undefined,
})
