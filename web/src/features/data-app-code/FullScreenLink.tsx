import { Maximize2, Minimize2 } from '@keboola/design/icons'
import { AppLink, IconButton } from '../../patterns'

export function codePageHref(slug: string, path: string): string {
  const base = `/apps/detail/${encodeURIComponent(slug)}/code`
  return path ? `${base}?file=${encodeURIComponent(path)}` : base
}

export function appCodeHref(slug: string, path: string): string {
  const base = `/apps/detail/${encodeURIComponent(slug)}`
  return path ? `${base}?file=${encodeURIComponent(path)}#code` : base
}

export function FullScreenLink({
  slug,
  path,
  exit = false,
}: {
  slug: string
  path: string
  exit?: boolean
}) {
  return (
    <IconButton
      label={exit ? 'Exit full screen' : 'Full screen'}
      variant="invisible"
      size="icon-sm"
      asChild
    >
      <AppLink href={exit ? appCodeHref(slug, path) : codePageHref(slug, path)}>
        {exit ? <Minimize2 aria-hidden size={16} /> : <Maximize2 aria-hidden size={16} />}
      </AppLink>
    </IconButton>
  )
}
