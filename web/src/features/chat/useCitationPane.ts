import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatApi } from './api'
import { sameClaim, type CitationOutcome, type ClaimRef } from './citation'
import type { SidePane } from './useSidePane'

interface Shown {
  current: ClaimRef
  anchor: string | null
  trail: ClaimRef[]
}

export interface CitationPane {
  claim: ClaimRef | null
  canGoBack: boolean
  result: UseQueryResult<CitationOutcome>
  open: (claim: ClaimRef, anchor: string) => void
  follow: (claim: ClaimRef) => void
  back: () => void
  close: () => void
}

export const useCitationPane = (
  client: Pick<ChatApi, 'citation'>,
  chatId: string | null,
  sidePane: SidePane,
): CitationPane => {
  const [shown, setShown] = useState<Shown | null>(null)
  const returnTo = useRef<HTMLElement | null>(null)
  const active = sidePane.isOpen('citation')
  const closePane = sidePane.close

  const claim = active && shown ? shown.current : null
  const result = useQuery({
    queryKey: ['chat', 'citation', claim?.kind ?? '', claim?.ref ?? ''],
    queryFn: () => client.citation(claim?.kind ?? '', claim?.ref ?? ''),
    enabled: claim !== null,
    retry: false,
    staleTime: 60_000,
    meta: { errorShownInline: true },
  })

  useEffect(() => {
    if (active) return
    setShown(null)
    const chip = returnTo.current
    returnTo.current = null
    if (chip?.isConnected) chip.focus()
  }, [active])

  useEffect(() => {
    setShown(null)
    closePane('citation')
  }, [chatId, closePane])

  const open = useCallback(
    (next: ClaimRef, anchor: string) => {
      if (active && shown && shown.anchor === anchor && sameClaim(shown.current, next)) {
        setShown(null)
        sidePane.close('citation')
        return
      }
      if (!active && document.activeElement instanceof HTMLElement)
        returnTo.current = document.activeElement
      setShown({ current: next, anchor, trail: [] })
      sidePane.open('citation')
    },
    [active, shown, sidePane],
  )

  const follow = useCallback(
    (next: ClaimRef) =>
      setShown((state) =>
        state
          ? { current: next, anchor: state.anchor, trail: [...state.trail, state.current] }
          : state,
      ),
    [],
  )

  const back = useCallback(
    () =>
      setShown((state) => {
        const previous = state?.trail[state.trail.length - 1]
        return state && previous
          ? { current: previous, anchor: state.anchor, trail: state.trail.slice(0, -1) }
          : state
      }),
    [],
  )

  const close = useCallback(() => {
    setShown(null)
    sidePane.close('citation')
  }, [sidePane])

  return { claim, canGoBack: (shown?.trail.length ?? 0) > 0, result, open, follow, back, close }
}
