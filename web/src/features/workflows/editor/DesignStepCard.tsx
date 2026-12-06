import type { ReactNode } from 'react'
import type { OverflowMenuItem } from '../../../patterns'
import type { FlowLane } from '../../../patterns/flowLayout'
import { StepCardHead } from '../StepCardHead'

export function DesignStepCard({
  kindLabel,
  title,
  lane,
  menu,
  onClose,
  footer,
  children,
}: {
  kindLabel: ReactNode
  title: string
  lane?: FlowLane
  menu?: OverflowMenuItem[]
  onClose: () => void
  footer?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-left">
      <StepCardHead kindLabel={kindLabel} title={title} lane={lane} menu={menu} onClose={onClose} />
      {children}
      {footer}
    </div>
  )
}
