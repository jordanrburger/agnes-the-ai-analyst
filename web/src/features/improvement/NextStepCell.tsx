import { AppLink, InfoTip } from '../../patterns'
import { useCanOpenAccess } from './access'
import type { Domain } from './types'
import { viewerNextStep, withCosigns } from './who-decides'

export interface NextStepCellProps {
  proposal: Parameters<typeof viewerNextStep>[0] & Parameters<typeof withCosigns>[1]
  domains: readonly Domain[]
}

export const NextStepCell = ({ proposal, domains }: NextStepCellProps) => {
  const step = withCosigns(viewerNextStep(proposal, domains, useCanOpenAccess()), proposal, domains)
  if (!step) return null
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {step.href ? <AppLink href={step.href}>{step.label}</AppLink> : <span>{step.label}</span>}
      {step.detail && <InfoTip label={`About: ${step.label}`}>{step.detail}</InfoTip>}
    </span>
  )
}
