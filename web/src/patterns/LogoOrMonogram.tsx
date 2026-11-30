import { useState } from 'react'
import { logoPlateBackground, useLogoPlate } from './logoPlate'

export interface LogoOrMonogramProps {
  name: string
  src?: string | null
  seed?: string
  size?: number
  neutral?: boolean
}

const HUES = ['data', 'plugin', 'memory', 'library', 'recipe', 'skill', 'agent'] as const

export function hueFor(seed: string): (typeof HUES)[number] {
  let hash = 0
  for (const ch of seed) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return HUES[hash % HUES.length] ?? 'data'
}

export const monogramInk = (hue: string): string =>
  `color-mix(in srgb, var(--ds-kind-${hue}) 85%, var(--ds-text-primary))`

export function monogram(name: string): string {
  const [first, second] = name.trim().split(/\s+/).filter(Boolean)
  if (!first) return '?'
  if (!second) return first.slice(0, 2).toUpperCase()
  return ((first[0] ?? '') + (second[0] ?? '')).toUpperCase()
}

const BOX = {
  display: 'inline-grid',
  verticalAlign: 'middle',
  placeItems: 'center',
  flexShrink: 0,
  overflow: 'hidden',
  borderRadius: 8,
} as const

export function LogoOrMonogram({ name, src, seed, size = 28, neutral }: LogoOrMonogramProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  const { plate, onLoad } = useLogoPlate(src)
  if (src && failedSrc !== src) {
    const glyph = Math.round(size * 0.6)
    return (
      <span
        aria-hidden
        data-logo="image"
        data-logo-plate={plate ?? undefined}
        style={{
          ...BOX,
          width: size,
          height: size,
          background: logoPlateBackground(plate),
          border: '1px solid var(--ds-border)',
        }}
      >
        <img
          src={src}
          alt=""
          width={glyph}
          height={glyph}
          onLoad={onLoad}
          onError={() => setFailedSrc(src)}
        />
      </span>
    )
  }
  const hue = hueFor(seed || name)
  return (
    <span
      aria-hidden
      data-logo="monogram"
      style={{
        ...BOX,
        width: size,
        height: size,
        fontSize: size > 30 ? 13 : 11,
        fontWeight: 700,
        letterSpacing: '0.02em',
        background: neutral ? 'var(--ds-surface-sunken)' : `var(--ds-kind-${hue}-soft)`,
        color: neutral ? 'var(--ds-text-secondary)' : monogramInk(hue),
        ...(neutral && { borderRadius: 'var(--ds-radius-pill)', fontWeight: 600 }),
      }}
    >
      {monogram(name)}
    </span>
  )
}
