import { EmptyState } from '@keboola/design'
import type { ReactNode } from 'react'

export interface OutcomeViewProps {
  mark: ReactNode
  markShape?: 'icon' | 'thumb'
  title: ReactNode
  description?: ReactNode
  children?: ReactNode
  actions?: ReactNode
  footnote?: ReactNode
}

export function OutcomeView({
  mark,
  markShape = 'icon',
  title,
  description,
  children,
  actions,
  footnote,
}: OutcomeViewProps) {
  return (
    <EmptyState className="outcome-view" data-outcome-view="">
      <EmptyState.Icon className={markShape === 'thumb' ? 'outcome-view__mark--thumb' : undefined}>
        {mark}
      </EmptyState.Icon>
      <div className="outcome-view__text">
        <EmptyState.Title>{title}</EmptyState.Title>
        {description ? <EmptyState.Description>{description}</EmptyState.Description> : null}
      </div>
      {children ? <div className="outcome-view__body">{children}</div> : null}
      {actions ? <EmptyState.Actions>{actions}</EmptyState.Actions> : null}
      {footnote ? <p className="outcome-view__footnote">{footnote}</p> : null}
    </EmptyState>
  )
}
