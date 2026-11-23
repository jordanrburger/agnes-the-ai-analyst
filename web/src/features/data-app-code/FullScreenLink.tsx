import { Maximize2, Minimize2 } from '@keboola/design/icons'
import { AppLink, IconButton } from '../../patterns'
import type { Viewing } from './compareOptions'

export function viewParam(viewing: Viewing): string | undefined {
  if (viewing.kind === 'mine') return undefined
  return viewing.kind === 'draft' ? viewing.slug : viewing.kind
}

function withQuery(base: string, path: string, view?: string): string {
  const parts = [
    path ? `file=${encodeURIComponent(path)}` : '',
    view ? `view=${encodeURIComponent(view)}` : '',
  ].filter(Boolean)
  return parts.length > 0 ? `${base}?${parts.join('&')}` : base
}

export function codePageHref(slug: string, path: string, view?: string): string {
  return withQuery(`/apps/detail/${encodeURIComponent(slug)}/code`, path, view)
}

export function appCodeHref(slug: string, path: string, view?: string): string {
  const base = `/apps/detail/${encodeURIComponent(slug)}`
  return path || view ? `${withQuery(base, path, view)}#code` : base
}

export function FullScreenLink({
  slug,
  path,
  view,
  exit = false,
  disabledReason,
}: {
  slug: string
  path: string
  view?: string
  exit?: boolean
  disabledReason?: string
}) {
  const label = exit ? 'Exit full screen' : 'Full screen'
  const icon = exit ? <Minimize2 aria-hidden size={16} /> : <Maximize2 aria-hidden size={16} />
  if (disabledReason)
    return (
      <IconButton label={label} variant="invisible" size="icon-sm" disabledReason={disabledReason}>
        {icon}
      </IconButton>
    )
  return (
    <IconButton label={label} variant="invisible" size="icon-sm" asChild>
      <AppLink href={exit ? appCodeHref(slug, path, view) : codePageHref(slug, path, view)}>
        {icon}
      </AppLink>
    </IconButton>
  )
}
