import type { ReactNode } from 'react'
import { ApprovalsSection } from './ApprovalsSection'
import { ExecutionSection } from './ExecutionSection'
import { GitAccessSection } from './GitAccessSection'
import { RunsSection } from './RunsSection'
import type { SectionChrome } from './SectionLoadFailure'
import { TriggersSection } from './TriggersSection'
import { AUTONOMY_KEYS, type AutonomyKey } from '../agent-settings/autonomyModel'
import { sectionId } from '../agent-settings/sectionLink'
import type { Autonomy } from '../agent-settings/useAutonomy'

export { sectionId } from '../agent-settings/sectionLink'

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
  keys,
  technical = true,
}: {
  keys?: readonly AutonomyKey[]
  technical?: boolean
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
  const shown = (key: AutonomyKey) => !keys || keys.includes(key)
  return (
    <>
      {shown('triggers') && (
        <TriggersSection
          chrome={chrome('triggers')}
          autonomy={autonomy}
          inboundEnabled={inboundEnabled}
        />
      )}
      {shown('approvals') && <ApprovalsSection chrome={chrome('approvals')} autonomy={autonomy} />}
      {shown('credentials') && (
        <GitAccessSection chrome={chrome('credentials')} autonomy={autonomy} />
      )}
      {shown('execution') && (
        <ExecutionSection
          chrome={chrome('execution')}
          autonomy={autonomy}
          toolsRuntime={toolsRuntime}
          modelRouting={modelRouting}
          technical={technical}
        />
      )}
      {shown('execution') && afterExecution?.(first + AUTONOMY_KEYS.indexOf('execution') + 1)}
      {shown('runs') && <RunsSection chrome={chrome('runs')} autonomy={autonomy} />}
    </>
  )
}
