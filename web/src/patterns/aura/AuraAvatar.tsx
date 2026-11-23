import {
  createElement,
  useEffect,
  useId,
  useRef,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { auraClass, auraVars, type AuraState } from './auraColors'
import { avatarTree, type SvgNode } from './avatarSvg'
import { followCursor } from './auraGaze'
import {
  GLASS_TONE,
  glassEnabled,
  hasLook,
  lookFor,
  refreshLooks,
  looksVersion,
  subscribeLooks,
  type LookHint,
} from '../glass/glassLooks'
import { gelSupported } from '../gel/engine'
import { GelCanvas } from '../gel/GelCanvas'
import { GEL_COLOR, gelCalm, gelShapeIndex, gelStateFor } from '../gel/gelLook'
import './aura.css'
import '../gel/gel.css'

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
  glass = false,
  look: lookOverride,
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
  glass?: boolean
  look?: LookHint | null
}) {
  const uid = `av${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  useSyncExternalStore(subscribeLooks, looksVersion, looksVersion)
  const look =
    !agnes && (glass || glassEnabled()) && gelSupported() ? lookFor(seed, lookOverride) : null
  const vars = auraVars(seed, size, agnes)
  if (look) {
    vars['--a-main'] = GLASS_TONE[look.colour].main
    vars['--a-light'] = GLASS_TONE[look.colour].light
  }
  const style = { ...vars, width: size, height: size } as CSSProperties
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (track && !look && ref.current) return followCursor(ref.current)
  }, [track, look])
  const unknown = Boolean(look) && !glass && !lookOverride?.accessory && !hasLook(seed)
  useEffect(() => {
    if (unknown) void refreshLooks()
  }, [unknown])
  return (
    <span
      ref={ref}
      className={`${auraClass(state, size, { agnes, awake })}${look ? ' aura--gel' : ''}${track ? ' aura--hero' : ''}${glow ? ' aura--glow' : ''}${flat ? ' aura--flat' : ''}${outline ? ' aura--outline' : ''}`}
      style={style}
      data-glass-look={look ? look.colour : undefined}
      aria-hidden
    >
      {look ? (
        <GelCanvas
          color={GEL_COLOR[look.colour][0]}
          color2={GEL_COLOR[look.colour][1]}
          shape={gelShapeIndex(look.shape)}
          state={gelStateFor(state, { draft: outline })}
          size={size}
          calm={gelCalm(size, track || awake)}
        />
      ) : (
        <svg className="aura-svg" viewBox="0 0 100 100">
          {draw(avatarTree(seed, uid, { agnes, state, size, outline }))}
        </svg>
      )}
    </span>
  )
}
