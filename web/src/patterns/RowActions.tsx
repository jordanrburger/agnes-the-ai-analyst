import { Button } from '@keboola/design'
import type { ReactNode } from 'react'

interface RowActionBase {
  label: string
  tone?: 'primary' | 'danger'
  disabled?: boolean
  disabledReason?: string
  icon?: ReactNode
  ariaLabel?: string
  title?: string
}

export type RowAction = RowActionBase &
  ({ href: string; onClick?: never } | { onClick: () => void; href?: never })

export interface RowActionsProps {
  actions: RowAction[]
}

const VARIANT = { primary: 'primary', danger: 'danger', neutral: 'secondary' } as const

export function RowActions({ actions }: RowActionsProps) {
  return (
    <div className="pattern-row-actions">
      {actions.map((action) => {
        const content = (
          <>
            {action.icon && <span aria-hidden="true">{action.icon}</span>}
            <span>{action.label}</span>
          </>
        )
        const common = {
          size: 'small',
          variant: VARIANT[action.tone ?? 'neutral'],
          'aria-label': action.ariaLabel,
          title: action.title,
        } as const
        if (action.href && !action.disabled) {
          return (
            <Button key={action.label} asChild {...common}>
              <a href={action.href} type={undefined}>
                {content}
              </a>
            </Button>
          )
        }
        return (
          <Button
            key={action.label}
            type="button"
            {...common}
            disabled={action.disabled}
            disabledReason={action.disabled ? action.disabledReason : undefined}
            onClick={action.onClick}
          >
            {content}
          </Button>
        )
      })}
    </div>
  )
}
