import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from 'react'
import { Button } from '@keboola/design'

export interface ToolbarButtonProps extends Omit<
  ComponentPropsWithoutRef<'button'>,
  'children' | 'type'
> {
  icon?: ReactNode
  children?: ReactNode
  count?: number
  active?: boolean
  iconOnly?: boolean
  disabledReason?: ReactNode
}

export const ToolbarButton = forwardRef<HTMLButtonElement, ToolbarButtonProps>(
  function ToolbarButton(
    { icon, children, count, active = false, iconOnly = false, className, ...rest },
    ref,
  ) {
    const classes = ['tb-btn', active ? 'is-active' : '', className ?? ''].filter(Boolean).join(' ')
    return (
      <Button
        ref={ref}
        type="button"
        variant="invisible"
        size={iconOnly ? 'icon-sm' : 'small'}
        className={classes}
        {...rest}
      >
        {icon}
        {children}
        {children !== undefined && count !== undefined && count > 0 && ' '}
        {count !== undefined && count > 0 && <span className="fbar-filter__n">{count}</span>}
      </Button>
    )
  },
)
