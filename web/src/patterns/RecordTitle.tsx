import type { ReactNode, Ref } from 'react'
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
  ref?: Ref<HTMLHeadingElement>
  tabIndex?: number
}

export function SectionTitle({
  children,
  variant,
  className,
  id,
  ref,
  tabIndex,
}: SectionTitleProps) {
  const Tag = usePaneSectionTag()
  const classes = ['section-title', variant && `section-title--${variant}`, className]
    .filter(Boolean)
    .join(' ')
  return (
    <Tag id={id} ref={ref} tabIndex={tabIndex} className={classes}>
      {children}
    </Tag>
  )
}
