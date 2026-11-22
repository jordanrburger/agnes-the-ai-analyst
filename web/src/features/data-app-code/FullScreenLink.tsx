import { Maximize2 } from '@keboola/design/icons'
import { AppLink, IconButton } from '../../patterns'

export function FullScreenLink({ slug, path }: { slug: string; path: string }) {
  const href = `/apps/detail/${encodeURIComponent(slug)}/code${path ? `?file=${encodeURIComponent(path)}` : ''}`
  return (
    <IconButton label="Full screen" variant="invisible" size="icon-sm" asChild>
      <AppLink href={href}>
        <Maximize2 aria-hidden size={16} />
      </AppLink>
    </IconButton>
  )
}
