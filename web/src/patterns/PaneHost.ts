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

export const PageTitledContext = createContext(false)

export function useListTitleTag(): 'h1' | 'h2' {
  return useContext(PageTitledContext) ? 'h2' : 'h1'
}

export function usePaneTitleTag(): 'h1' | 'h2' {
  return useContext(SplitPaneContext) ? 'h2' : 'h1'
}

export function usePaneSectionTag(): 'h2' | 'h3' {
  return useContext(SplitPaneContext) ? 'h3' : 'h2'
}

export function useSectionSubheadingLevel(): 3 | 4 {
  return useContext(SplitPaneContext) ? 4 : 3
}

export function useSectionSubheadingTag(): 'h3' | 'h4' {
  return useSectionSubheadingLevel() === 4 ? 'h4' : 'h3'
}
