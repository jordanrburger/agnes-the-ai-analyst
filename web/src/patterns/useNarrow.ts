import { useEffect, useState } from 'react'

export const PHONE_QUERY = '(max-width: 640px)'
export const SPLIT_QUERY =
  '(max-width: 939px), (max-width: 1023px) and (pointer: coarse) and (max-device-width: 479px), (max-width: 1023px) and (pointer: coarse) and (max-device-height: 479px)'
export const SPLIT_WITH_NAV_QUERY = '(max-width: 1439px)'

export function useNarrow(query: string = PHONE_QUERY): boolean {
  const [narrow, setNarrow] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.(query).matches === true,
  )
  useEffect(() => {
    const media = window.matchMedia?.(query)
    if (!media) return
    const update = () => setNarrow(media.matches)
    update()
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return narrow
}
