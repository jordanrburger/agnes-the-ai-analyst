import { createContext, useContext } from 'react'

export interface PaneHost {
  element: HTMLElement | null
}

export const PaneHostContext = createContext<PaneHost | null>(null)

export function usePaneHost(): PaneHost | null {
  return useContext(PaneHostContext)
}

export const InlineSidePanelContext = createContext(false)
