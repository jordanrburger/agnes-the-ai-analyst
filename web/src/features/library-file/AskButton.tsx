import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { AppLink } from '../../patterns'

export const AskButton = ({ href, brand }: { href: string; brand: string }) => (
  <Button asChild variant="secondary">
    <AppLink className="page-header__action-button" href={href}>
      <SparklesIcon className="tw:size-4" aria-hidden="true" />
      Ask {brand}
    </AppLink>
  </Button>
)
