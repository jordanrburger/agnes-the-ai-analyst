import { useEffect, useRef } from 'react'

export function NodeHost({ nodes, className }: { nodes: readonly Node[]; className?: string }) {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = host.current
    if (!el) return
    el.replaceChildren(...nodes)
  }, [nodes])
  return <div ref={host} className={className} />
}
