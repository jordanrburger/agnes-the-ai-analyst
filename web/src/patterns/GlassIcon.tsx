import type { CSSProperties, ReactNode } from 'react'
import './GlassIcon.css'

export interface GlassIconProps {
  children: ReactNode
  size: number
  radius: number
  colour: string
  soft: string
  ink: string
  glass?: boolean
  dataKindTile?: string
  dimmed?: boolean
}

export function GlassIcon({
  children,
  size,
  radius,
  colour,
  soft,
  ink,
  glass = true,
  dataKindTile,
  dimmed = false,
}: GlassIconProps) {
  const style = {
    '--gi-size': `${size}px`,
    '--gi-radius': `${radius}px`,
    '--gi-colour': colour,
    '--gi-soft': soft,
    '--gi-ink': ink,
  } as CSSProperties
  return (
    <span
      aria-hidden
      className="glass-icon"
      data-glass={glass ? '' : undefined}
      data-kind-tile={dataKindTile}
      data-dimmed={dimmed || undefined}
      style={style}
    >
      {glass && <span className="glass-icon__back" />}
      <span className="glass-icon__front">{children}</span>
    </span>
  )
}
