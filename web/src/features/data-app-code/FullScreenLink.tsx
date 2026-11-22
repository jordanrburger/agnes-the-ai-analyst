import { Button } from '@keboola/design'
import { Maximize2 } from '@keboola/design/icons'
import { AppLink } from '../../patterns'

export function FullScreenLink({ slug, path }: { slug: string; path: string }) {
  const href = `/apps/detail/${encodeURIComponent(slug)}/code${path ? `?file=${encodeURIComponent(path)}` : ''}`
  return (
    <Button asChild variant="secondary" size="small">
      <AppLink href={href}>
        <Maximize2 aria-hidden size={16} />
        Full screen
      </AppLink>
    </Button>
  )
}
