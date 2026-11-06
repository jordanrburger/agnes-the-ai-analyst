import { useEffect, useId, useSyncExternalStore, type CSSProperties, type ReactNode } from 'react'
import { useMotionEnv } from './motionEnv'

const claims: string[] = []
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((fn) => fn())

function claim(id: string) {
  if (!claims.includes(id)) claims.push(id)
  emit()
  return () => {
    const at = claims.indexOf(id)
    if (at >= 0) claims.splice(at, 1)
    emit()
  }
}

const subscribe = (fn: () => void) => {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export interface AiBeamProps {
  active: boolean
  ready?: boolean
  quiet?: boolean
  radius?: number | string
  inline?: boolean
  className?: string
  children: ReactNode
}

export function AiBeam({
  active,
  ready = false,
  quiet = false,
  radius = 16,
  inline = false,
  className,
  children,
}: AiBeamProps) {
  const id = useId()
  const motion = useMotionEnv()
  useEffect(() => (active ? claim(id) : undefined), [active, id])
  const owner = useSyncExternalStore(
    subscribe,
    () => claims[0] ?? null,
    () => null,
  )
  const on = active && owner === id
  const style = {
    '--ai-beam-radius': typeof radius === 'number' ? `${radius}px` : radius,
    '--ai-beam-play-state': motion.hidden ? 'paused' : 'running',
    display: inline ? 'inline-block' : undefined,
  } as CSSProperties
  return (
    <div
      className={`ai-beam${quiet ? ' ai-beam--quiet' : ''}${className ? ` ${className}` : ''}`}
      data-ai-beam={on ? 'on' : ready ? 'ready' : 'off'}
      style={style}
    >
      {children}
      <AiBeamTrace />
    </div>
  )
}

function AiBeamTrace() {
  return (
    <span className="ai-beam-trace" aria-hidden="true">
      <span className="ai-beam-comet" />
      <span className="ai-beam-comet ai-beam-comet--second" />
    </span>
  )
}
