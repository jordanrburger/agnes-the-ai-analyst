import { LogoOrMonogram, type PageHeaderMedia } from '../../patterns'

export const mcpLogoSrc = (slug: string | null | undefined) =>
  slug ? `/static/icons/mcp/${encodeURIComponent(slug)}.svg` : null

export const mcpHeaderMedia = (slug: string | null | undefined, name: string): PageHeaderMedia => ({
  name,
  src: mcpLogoSrc(slug),
  seed: slug || name,
  shape: 'logo',
})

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
  const src = hasIcon !== false ? mcpLogoSrc(slug) : null
  return <LogoOrMonogram name={name} src={src} seed={slug || name} size={size} />
}
