import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'

export interface AskButtonProps {
  recipeTitle: string
  brand: string
}

export function AskButton({ recipeTitle, brand }: AskButtonProps) {
  const ask = `Walk me through the ${recipeTitle} recipe and adapt it to my data.`
  return (
    <Button asChild variant="primary">
      <a className="page-header__action-button" href={`/chat?q=${encodeURIComponent(ask)}`}>
        <SparklesIcon className="tw:size-4" aria-hidden="true" />
        Ask {brand}
      </a>
    </Button>
  )
}
