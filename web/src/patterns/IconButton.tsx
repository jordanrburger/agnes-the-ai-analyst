import { Children, forwardRef, type ComponentProps, type ReactNode } from 'react'
import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { Info as InfoIcon } from '@keboola/design/icons'

export interface IconButtonProps extends Omit<ComponentProps<typeof Button>, 'aria-label'> {
  label: string
  tooltip?: string
  tooltipPlacement?: ComponentProps<typeof Tooltip>['placement']
}

function hasVisibleText(children: ReactNode): boolean {
  return Children.toArray(children).some(
    (child) => (typeof child === 'string' && child.trim() !== '') || typeof child === 'number',
  )
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, tooltip, tooltipPlacement = 'top', type = 'button', children, disabledReason, ...rest },
  ref,
) {
  if (disabledReason)
    return (
      <Button
        ref={ref}
        type={type}
        aria-label={hasVisibleText(children) ? undefined : label}
        disabledReason={
          <>
            {label}: {disabledReason}
          </>
        }
        {...rest}
      >
        {children}
      </Button>
    )
  return (
    <TooltipProvider>
      <Tooltip tooltip={tooltip ?? label} placement={tooltipPlacement} triggerAsChild>
        <Button
          ref={ref}
          type={type}
          aria-label={hasVisibleText(children) ? undefined : label}
          {...rest}
        >
          {children}
        </Button>
      </Tooltip>
    </TooltipProvider>
  )
})

const INFO_TIP_HIT_AREA = { margin: -5 }

export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  return (
    <TooltipProvider>
      <Tooltip tooltip={children} placement="top" triggerAsChild>
        <button
          type="button"
          className="tw:inline-flex tw:size-6 tw:items-center tw:justify-center tw:align-middle"
          style={INFO_TIP_HIT_AREA}
          aria-label={label}
        >
          <InfoIcon aria-hidden size={14} />
        </button>
      </Tooltip>
    </TooltipProvider>
  )
}
