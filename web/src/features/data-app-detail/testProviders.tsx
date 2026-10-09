import { TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'

export function DataAppDetailTestProviders({ children }: { children: ReactNode }) {
  return <TooltipProvider>{children}</TooltipProvider>
}
