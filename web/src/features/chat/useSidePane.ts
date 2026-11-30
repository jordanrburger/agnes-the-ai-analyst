import { useCallback, useMemo, useState } from 'react'

export type SidePaneKind =
  | 'files'
  | 'artifact'
  | 'deck'
  | 'citation'
  | 'document'
  | 'app'
  | 'agent'
  | 'run'
  | 'computer'

export interface SidePane {
  active: SidePaneKind | null
  isOpen: (kind: SidePaneKind) => boolean
  open: (kind: SidePaneKind) => void
  close: (kind: SidePaneKind) => void
  set: (kind: SidePaneKind, open: boolean) => void
  closeAll: () => void
}

export const useSidePane = (): SidePane => {
  const [active, setActive] = useState<SidePaneKind | null>(null)
  const open = useCallback((kind: SidePaneKind) => setActive(kind), [])
  const close = useCallback(
    (kind: SidePaneKind) => setActive((current) => (current === kind ? null : current)),
    [],
  )
  const set = useCallback(
    (kind: SidePaneKind, next: boolean) =>
      setActive((current) => (next ? kind : current === kind ? null : current)),
    [],
  )
  const closeAll = useCallback(() => setActive(null), [])
  return useMemo(
    () => ({ active, isOpen: (kind) => active === kind, open, close, set, closeAll }),
    [active, open, close, set, closeAll],
  )
}
