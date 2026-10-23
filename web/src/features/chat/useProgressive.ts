import { useEffect, useState } from 'react'

const FIRST_PAINT = 12
const CHUNK = 6

export const useProgressive = (total: number, key: unknown) => {
  const [state, setState] = useState({ key, total, hidden: Math.max(0, total - FIRST_PAINT) })
  const fresh = state.key !== key || (state.total === 0 && total > 0)
  const hidden = fresh ? Math.max(0, total - FIRST_PAINT) : Math.min(state.hidden, total)
  if (fresh || state.total !== total) setState({ key, total, hidden })

  useEffect(() => {
    if (hidden === 0) return
    const frame = requestAnimationFrame(() =>
      setState((prev) => ({ ...prev, hidden: Math.max(0, Math.min(prev.hidden, hidden) - CHUNK) })),
    )
    return () => cancelAnimationFrame(frame)
  }, [hidden])

  useEffect(() => {
    const flush = () => setState((prev) => ({ ...prev, hidden: 0 }))
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'f') flush()
    }
    document.addEventListener('keydown', onKey, true)
    window.addEventListener('beforeprint', flush)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      window.removeEventListener('beforeprint', flush)
    }
  }, [])

  return { hidden, flush: () => setState((prev) => ({ ...prev, hidden: 0 })) }
}
