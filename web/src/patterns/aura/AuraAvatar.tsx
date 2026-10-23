import { createElement, useEffect, useId, useRef, type CSSProperties, type ReactNode } from 'react'
import { auraClass, auraVars, type AuraState } from './auraColors'
import { avatarTree, type SvgNode } from './avatarSvg'
import { followCursor } from './auraGaze'
import './aura.css'

export type { AuraState }

const draw = (nodes: SvgNode[]): ReactNode[] =>
  nodes.map((n, i) =>
    createElement(n.tag, { key: i, ...n.attrs }, n.children ? draw(n.children) : undefined),
  )

export function AuraAvatar({
  seed,
  size = 32,
  state = 'idle',
  agnes = false,
  awake = false,
  track = false,
  glow = false,
  flat = false,
  outline = false,
}: {
  seed: string
  size?: number
  state?: AuraState
  agnes?: boolean
  awake?: boolean
  track?: boolean
  glow?: boolean
  flat?: boolean
  outline?: boolean
}) {
  const uid = `av${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  const style = { ...auraVars(seed, size, agnes), width: size, height: size } as CSSProperties
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (track && ref.current) return followCursor(ref.current)
  }, [track])
  return (
    <span
      ref={ref}
      className={`${auraClass(state, size, { agnes, awake })}${track ? ' aura--hero' : ''}${glow ? ' aura--glow' : ''}${flat ? ' aura--flat' : ''}${outline ? ' aura--outline' : ''}`}
      style={style}
      aria-hidden
    >
      <svg className="aura-svg" viewBox="0 0 100 100">
        {draw(avatarTree(seed, uid, { agnes, state, size, outline }))}
      </svg>
    </span>
  )
}
