import { createContext, useContext } from 'react'

export interface PaneHost {
  element: HTMLElement | null
}

export const PaneHostContext = createContext<PaneHost | null>(null)

export function usePaneHost(): PaneHost | null {
  return useContext(PaneHostContext)
}

/** Set by a host that already provides the header and close (the Inbox pane): a
    `SidePanel` below renders its subtitle, body and footer in place instead of as a
    drawer, so the page shows one title and one close. */
export const InlineSidePanelContext = createContext(false)
