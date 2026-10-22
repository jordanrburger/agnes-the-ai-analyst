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
