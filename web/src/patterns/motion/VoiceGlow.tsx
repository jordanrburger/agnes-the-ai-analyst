import { useCallback, type ReactNode } from 'react'
import { cssColour, useLazyModule, useMotionEnv } from './motionEnv'

const loadVoice = () => import('voice-glow')

const CALM = { flow: 0, distortion: 0, bend: 0, staticColors: true, spread: 0 } as const

export interface VoiceGlowProps {
  stream?: MediaStream | null
  level?: number | (() => number)
  thinking?: boolean
  active?: boolean
  host?: 'default' | 'pill' | 'mobile'
  radius?: number
  children: ReactNode
}

export function VoiceGlow({
  stream = null,
  level,
  thinking = false,
  active = true,
  host = 'default',
  radius,
  children,
}: VoiceGlowProps) {
  const env = useMotionEnv()
  const voice = useLazyModule(loadVoice, env.look)
  const sweep = useCallback(() => {
    const t = performance.now() / 1000
    return { gather: 1, offset: Math.sin(t * 1.4) * 0.55, stretch: 0.25, heldLevel: 0.45 }
  }, [])
  if (!env.look || !voice) return <div className="voice-glow">{children}</div>
  const blue = cssColour('--ds-ai-blue', '#2f6bff')
  const violet = cssColour('--ds-ai-violet', '#8a5cff')
  return (
    <voice.VoiceBeam
      className="voice-glow"
      type={host}
      stream={thinking ? null : stream}
      level={level}
      motion={thinking && !env.reduced ? sweep : null}
      colors={[blue, violet, blue, violet, blue, violet, blue]}
      bandColors={{ core: blue, above: violet, mid: blue, below: violet }}
      theme={env.dark ? 'dark' : 'light'}
      active={active}
      paused={env.hidden}
      {...(env.reduced ? CALM : {})}
      borderRadius={radius}
    >
      {children}
    </voice.VoiceBeam>
  )
}
