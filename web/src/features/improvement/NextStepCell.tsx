import { AppLink, InfoTip } from '../../patterns'
import { useCanOpenAccess } from './access'
import type { Domain } from './types'
import { viewerNextStep } from './who-decides'

export interface NextStepCellProps {
  proposal: Parameters<typeof viewerNextStep>[0]
  domains: readonly Domain[]
}

export const NextStepCell = ({ proposal, domains }: NextStepCellProps) => {
  const step = viewerNextStep(proposal, domains, useCanOpenAccess())
  if (!step) return null
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {step.href ? <AppLink href={step.href}>{step.label}</AppLink> : <span>{step.label}</span>}
      {step.detail && <InfoTip label={`About: ${step.label}`}>{step.detail}</InfoTip>}
    </span>
  )
}
