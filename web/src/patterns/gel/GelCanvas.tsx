import { useEffect, useRef } from 'react'
import { createGelBot, type GelBot, type GelOptions } from './engine'

export function GelCanvas({ color, color2, shape, state, size, calm }: GelOptions) {
  const host = useRef<HTMLSpanElement>(null)
  const bot = useRef<GelBot | null>(null)
  const latest = useRef<GelOptions>({ color, color2, shape, state, size, calm })
  latest.current = { color, color2, shape, state, size, calm }
  useEffect(() => {
    const el = host.current
    if (!el) return
    const created = createGelBot({ ...latest.current, size })
    if (!created) return
    bot.current = created
    el.replaceChildren(created.el)
    return () => {
      created.destroy()
      bot.current = null
    }
  }, [size])
  useEffect(() => {
    bot.current?.update({ color, color2, shape, state, calm })
  }, [color, color2, shape, state, calm])
  return <span ref={host} className="gel-host" />
}
