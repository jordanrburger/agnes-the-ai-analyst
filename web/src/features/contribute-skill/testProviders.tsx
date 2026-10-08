import { TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'

export function ContributeSkillTestProviders({ children }: { children: ReactNode }) {
  return <TooltipProvider>{children}</TooltipProvider>
}
