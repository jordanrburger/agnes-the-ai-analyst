import type { CSSProperties } from 'react'
import { AuraAvatar } from './aura/AuraAvatar'
import { auraTint, type AuraState } from './aura/auraColors'
import type { StatusTone } from './statusWords'
import { GLASS_TONE, glassEnabled, lookFor, type LookHint } from './glass/glassLooks'
import './AgentAvatar.css'

export type AgentAvatarState = AuraState

const STATUS_AVATAR: Partial<Record<StatusTone, AgentAvatarState>> = {
  failed: 'error',
  'needs-you': 'attention',
  stuck: 'working',
  running: 'working',
}

export const avatarStateFor = (tone: StatusTone): AgentAvatarState => STATUS_AVATAR[tone] ?? 'idle'

export interface AgentAvatarProps {
  seed: string
  size?: number
  state?: AgentAvatarState
  kind?: 'named' | 'default' | 'gone'
  plate?: boolean
  awake?: boolean
  track?: boolean
  glow?: boolean
  flat?: boolean
  outline?: boolean
  glass?: boolean
  look?: LookHint | null
}

export function AgentAvatar({
  seed,
  size = 32,
  state = 'idle',
  kind = 'named',
  plate = false,
  awake = false,
  track = false,
  glow = false,
  flat = false,
  outline = false,
  glass = false,
  look,
}: AgentAvatarProps) {
  const agnes = kind === 'default'
  const agentSeed = seed || 'agent'
  const avatar = (
    <span
      className={`aav-wrap is-${state}${kind === 'gone' ? ' is-gone' : ''}`}
      style={{ width: size, height: size }}
      data-agent-avatar-family={agnes ? 'agnes' : 'agent'}
      aria-hidden
    >
      <AuraAvatar
        seed={agentSeed}
        size={size}
        state={kind === 'gone' ? 'offline' : state}
        agnes={agnes}
        awake={awake}
        track={track}
        glow={glow && kind !== 'gone'}
        flat={flat}
        outline={outline && kind !== 'gone'}
        glass={glass}
        look={look}
      />
    </span>
  )
  if (!plate) return avatar
  const box = Math.round(size * 1.3)
  return (
    <span
      className="aav-plate"
      style={
        {
          '--aav-tint':
            !agnes && glassEnabled()
              ? GLASS_TONE[lookFor(agentSeed, look).colour].main
              : auraTint(agentSeed, agnes),
          width: box,
          height: box,
        } as CSSProperties
      }
    >
      {avatar}
    </span>
  )
}
