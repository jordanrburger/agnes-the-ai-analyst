import { AppLink } from '../../patterns/AppLink'
import { Button, ClipboardButton, TooltipProvider } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { chatHref, type PageHeaderProps } from '../../patterns'

export interface HeaderActionsProps {
  recipeTitle: string
  brand: string
  sql?: string | null
  canChat: boolean
  editHref?: string
}

export function headerActions({
  recipeTitle,
  brand,
  sql,
  canChat,
  editHref,
}: HeaderActionsProps): Pick<PageHeaderProps, 'primaryAction' | 'secondaryAction' | 'menu'> {
  const ask = `Walk me through the ${recipeTitle} recipe and adapt it to my data.`
  return {
    secondaryAction:
      canChat && sql ? (
        <Button asChild variant="secondary">
          <AppLink className="page-header__action-button" href={chatHref(ask)}>
            <SparklesIcon className="tw:size-4" aria-hidden="true" />
            Adapt with {brand}
          </AppLink>
        </Button>
      ) : undefined,
    primaryAction: sql ? (
      <TooltipProvider>
        <ClipboardButton text={sql} variant="primary" tooltip="Copy SQL">
          Copy SQL
        </ClipboardButton>
      </TooltipProvider>
    ) : undefined,
    menu: editHref ? [{ label: 'Edit or delete recipe', href: editHref }] : undefined,
  }
}
