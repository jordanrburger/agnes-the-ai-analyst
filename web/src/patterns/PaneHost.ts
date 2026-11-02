import { createContext, useContext } from 'react'

export interface PaneHost {
  element: HTMLElement | null
}

export const PaneHostContext = createContext<PaneHost | null>(null)

export function usePaneHost(): PaneHost | null {
  return useContext(PaneHostContext)
}

export const InlineSidePanelContext = createContext(false)

export const SplitPaneContext = createContext(false)

export function usePaneTitleTag(): 'h1' | 'h2' {
  return useContext(SplitPaneContext) ? 'h2' : 'h1'
}

export function useSectionSubheadingTag(): 'h3' | 'h4' {
  return useContext(SplitPaneContext) ? 'h4' : 'h3'
}
