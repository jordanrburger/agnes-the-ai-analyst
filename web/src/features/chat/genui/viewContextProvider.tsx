import { createContext, useContext, type ReactNode } from 'react'

export interface ViewHost {
  chatId: string | null
  messageId: string
  onAsk?: (text: string) => void
  onFocusComposer?: () => void
  askBlockedReason?: string
  replied?: string
}

const ViewHostContext = createContext<ViewHost | null>(null)

export const ViewHostProvider = ({ host, children }: { host: ViewHost; children: ReactNode }) => (
  <ViewHostContext.Provider value={host}>{children}</ViewHostContext.Provider>
)

export const useViewHost = (): ViewHost | null => useContext(ViewHostContext)
