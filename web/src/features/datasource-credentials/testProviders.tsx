import { TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'

export function DatasourceCredentialsTestProviders({ children }: { children: ReactNode }) {
  return <TooltipProvider>{children}</TooltipProvider>
}
