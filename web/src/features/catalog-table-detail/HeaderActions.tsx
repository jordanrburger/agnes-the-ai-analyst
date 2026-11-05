import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { chatHref, type PageHeaderProps } from '../../patterns'

export interface HeaderActionsProps {
  tableName: string
  brand: string
  canChat: boolean
  onPreview: () => void
}

export function headerActions({
  tableName,
  brand,
  canChat,
  onPreview,
}: HeaderActionsProps): Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction'> {
  const ask = `Show me a sample of the ${tableName} table and what I can query from it.`
  return {
    secondaryAction: canChat ? (
      <Button asChild variant="secondary">
        <AppLink className="page-header__action-button" href={chatHref(ask)}>
          <SparklesIcon className="tw:size-4" aria-hidden="true" />
          Ask {brand}
        </AppLink>
      </Button>
    ) : undefined,
    primaryAction: (
      <Button type="button" variant="primary" onClick={onPreview}>
        Preview data
      </Button>
    ),
  }
}
