import { LogoOrMonogram } from '../../patterns'

export function McpIcon({
  slug,
  name,
  size = 28,
  hasIcon,
}: {
  slug: string | null | undefined
  name: string
  size?: number
  hasIcon?: boolean
}) {
  const src = slug && hasIcon !== false ? `/static/icons/mcp/${encodeURIComponent(slug)}.svg` : null
  return <LogoOrMonogram name={name} src={src} seed={slug || name} size={size} />
}
