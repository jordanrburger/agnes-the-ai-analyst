import { useEffect, useState } from 'react'

const NARROW_QUERY = '(max-width: 640px)'

/** Whether the viewport is phone-width. A page whose table needs more room
    before it fits can pass its own query. */
export function useNarrow(query: string = NARROW_QUERY): boolean {
  const [narrow, setNarrow] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.(query).matches === true,
  )
  useEffect(() => {
    const media = window.matchMedia?.(query)
    if (!media) return
    const update = () => setNarrow(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return narrow
}
