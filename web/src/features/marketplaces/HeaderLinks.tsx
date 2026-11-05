import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'

export function FormatGuideLink() {
  return (
    <Button asChild variant="secondary">
      <AppLink
        href="/marketplace/format-guide"
        target="_blank"
        rel="noopener"
        title="Open the marketplace-metadata.json format guide in a new tab"
        aria-label="Format guide (opens in a new tab)"
      >
        Format guide →
      </AppLink>
    </Button>
  )
}
