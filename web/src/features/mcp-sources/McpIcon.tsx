import { useState } from 'react'
import { initials } from './catalog'

const HUES = ['data', 'plugin', 'memory', 'library', 'recipe', 'skill', 'agent'] as const

function hueFor(seed: string): (typeof HUES)[number] {
  let hash = 0
  for (const ch of seed) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return HUES[hash % HUES.length] ?? 'data'
}

const BOX = {
  display: 'inline-grid',
  verticalAlign: 'middle',
  placeItems: 'center',
  flexShrink: 0,
  overflow: 'hidden',
  borderRadius: 8,
} as const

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
  const [failed, setFailed] = useState(false)
  if (slug && hasIcon !== false && !failed) {
    const glyph = Math.round(size * 0.6)
    return (
      <span
        aria-hidden
        style={{
          ...BOX,
          width: size,
          height: size,
          background: 'white',
          border: '1px solid var(--ds-border)',
        }}
      >
        <img
          src={`/static/icons/mcp/${encodeURIComponent(slug)}.svg`}
          alt=""
          width={glyph}
          height={glyph}
          onError={() => setFailed(true)}
        />
      </span>
    )
  }
  const hue = hueFor(slug || name)
  return (
    <span
      aria-hidden
      style={{
        ...BOX,
        width: size,
        height: size,
        fontSize: size > 30 ? 13 : 11,
        fontWeight: 700,
        letterSpacing: '0.02em',
        background: `var(--ds-kind-${hue}-soft)`,
        color: `var(--ds-kind-${hue})`,
      }}
    >
      {initials(name)}
    </span>
  )
}
