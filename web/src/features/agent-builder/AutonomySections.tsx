import type { ReactNode } from 'react'
import { ApprovalsSection } from './ApprovalsSection'
import { ExecutionSection } from './ExecutionSection'
import { GitAccessSection } from './GitAccessSection'
import { RunsSection } from './RunsSection'
import type { SectionChrome } from './SectionLoadFailure'
import { TriggersSection } from './TriggersSection'
import { AUTONOMY_KEYS, type AutonomyKey } from './autonomyModel'
import { sectionId } from './sectionLink'
import type { Autonomy } from './useAutonomy'

export { sectionId } from './sectionLink'

export interface SectionOpenState {
  isOpen: (key: string) => boolean
  setOpen: (key: string, open: boolean) => void
}

export function AutonomySections({
  autonomy,
  first,
  open,
  inboundEnabled,
  toolsRuntime,
  modelRouting,
  afterExecution,
}: {
  autonomy: Autonomy
  first: number
  open: SectionOpenState
  inboundEnabled: boolean | null | undefined
  toolsRuntime: boolean
  modelRouting: boolean
  afterExecution?: (number: number) => ReactNode
}) {
  const chrome = (key: AutonomyKey): SectionChrome => ({
    number: first + AUTONOMY_KEYS.indexOf(key) + (afterExecution && key === 'runs' ? 1 : 0),
    id: sectionId(key),
    open: open.isOpen(key),
    onOpenChange: (next) => open.setOpen(key, next),
  })
  return (
    <>
      <TriggersSection
        chrome={chrome('triggers')}
        autonomy={autonomy}
        inboundEnabled={inboundEnabled}
      />
      <ApprovalsSection chrome={chrome('approvals')} autonomy={autonomy} />
      <GitAccessSection chrome={chrome('credentials')} autonomy={autonomy} />
      <ExecutionSection
        chrome={chrome('execution')}
        autonomy={autonomy}
        toolsRuntime={toolsRuntime}
        modelRouting={modelRouting}
      />
      {afterExecution?.(first + AUTONOMY_KEYS.indexOf('execution') + 1)}
      <RunsSection chrome={chrome('runs')} autonomy={autonomy} />
    </>
  )
}
