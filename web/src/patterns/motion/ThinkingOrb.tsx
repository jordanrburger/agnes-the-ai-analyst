import type { ReactNode } from 'react'
import { cssColour, useLazyModule, useMotionEnv } from './motionEnv'

export type ThinkingMoment = 'thinking' | 'searching' | 'writing' | 'listening' | 'connecting'

const ORB_STATE = {
  thinking: 'working',
  searching: 'searching',
  writing: 'composing',
  listening: 'listening',
  connecting: 'connecting',
} as const

const WORD: Record<ThinkingMoment, string> = {
  thinking: 'Thinking',
  searching: 'Searching',
  writing: 'Writing',
  listening: 'Listening',
  connecting: 'Connecting',
}

const loadOrbs = () => import('thinking-orbs')

const DOT_SIZE = { 20: 1.4, 32: 1.15, 64: 1 } as const

export interface ThinkingOrbProps {
  moment?: ThinkingMoment
  size?: 20 | 32 | 64
  label?: string
  fallback?: ReactNode
}

export function ThinkingOrb({
  moment = 'thinking',
  size = 20,
  label,
  fallback = null,
}: ThinkingOrbProps) {
  const env = useMotionEnv()
  const orbs = useLazyModule(loadOrbs, env.look)
  if (!env.look) return <>{fallback}</>
  const name = label ?? WORD[moment]
  return (
    <span
      className="thinking-orb"
      role="status"
      aria-label={name}
      style={{ width: size, height: size }}
    >
      {orbs ? (
        <orbs.ThinkingOrb
          state={ORB_STATE[moment]}
          size={size}
          dotSize={DOT_SIZE[size]}
          theme={env.dark ? 'dark' : 'light'}
          color={cssColour('--ds-ai-blue', '#2f6bff')}
          paused={env.reduced || env.hidden}
          aria-hidden
        />
      ) : (
        <span className="thinking-orb__seed" aria-hidden />
      )}
    </span>
  )
}
