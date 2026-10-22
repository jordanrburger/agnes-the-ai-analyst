import { Button } from '@keboola/design'
import { CloudOff } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import './SectionEmpty.css'

export interface SectionEmptyProps {
  icon: ReactNode
  title: string
  children?: ReactNode
  action?: ReactNode
}

export function SectionEmpty({ icon, title, children, action }: SectionEmptyProps) {
  return (
    <div className="section-empty">
      <span className="section-empty__icon" aria-hidden="true">
        {icon}
      </span>
      <div className="section-empty__text">
        <p className="section-empty__title">{title}</p>
        {children && <p className="section-empty__line">{children}</p>}
      </div>
      {action && <div className="section-empty__action">{action}</div>}
    </div>
  )
}

export interface SectionFailedProps {
  title: string
  children?: ReactNode
  onRetry?: () => void
}

export function SectionFailed({
  title,
  children = 'Something went wrong on our side. Try again in a moment.',
  onRetry,
}: SectionFailedProps) {
  return (
    <div role="status">
      <SectionEmpty
        icon={<CloudOff />}
        title={title}
        action={
          onRetry && (
            <Button variant="secondary" size="small" onClick={onRetry}>
              Retry
            </Button>
          )
        }
      >
        {children}
      </SectionEmpty>
    </div>
  )
}
