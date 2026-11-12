import type { ReactNode } from 'react'
import { usePaneSectionTag, usePaneTitleTag } from './PaneHost'

export interface RecordTitleProps {
  children: ReactNode
  variant?: 'bar'
  className?: string
  title?: string
}

export function RecordTitle({ children, variant, className, title }: RecordTitleProps) {
  const Tag = usePaneTitleTag()
  const classes = ['record-title', variant && `record-title--${variant}`, className]
    .filter(Boolean)
    .join(' ')
  return (
    <Tag className={classes} title={title}>
      {children}
    </Tag>
  )
}

export interface SectionTitleProps {
  children: ReactNode
  variant?: 'lead'
  className?: string
  id?: string
}

export function SectionTitle({ children, variant, className, id }: SectionTitleProps) {
  const Tag = usePaneSectionTag()
  const classes = ['section-title', variant && `section-title--${variant}`, className]
    .filter(Boolean)
    .join(' ')
  return (
    <Tag id={id} className={classes}>
      {children}
    </Tag>
  )
}
