import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from 'react'
import { Button } from '@keboola/design'

export interface ToolbarButtonProps extends Omit<
  ComponentPropsWithoutRef<'button'>,
  'children' | 'type'
> {
  /** Leading glyph, ~16px. Decorative: the label carries the name. */
  icon?: ReactNode
  /** The visible label. Omit it for an icon-only button and pass `aria-label`. */
  children?: ReactNode
  /** Applied-filter count. A small primary pill beside the label when above zero; rendered
      hidden at zero so the button's structure matches the server-rendered toolbar. */
  count?: number
  /** Something is applied through this control: the label takes the primary colour. */
  active?: boolean
}

/** The one quiet toolbar trigger (Filter, Display, Add filter): borderless, a hover
    background, small. `filter_toolbar.css` restyles the Jinja `.fbar-filter__btn`
    to match it, so the two stacks read as the same control. Ref and every other
    button prop pass through, so it works as a Popover trigger (`asChild`) and as
    FacetFilter's focus target. */
export const ToolbarButton = forwardRef<HTMLButtonElement, ToolbarButtonProps>(
  function ToolbarButton({ icon, children, count, active = false, className, ...rest }, ref) {
    const classes = ['tb-btn', active ? 'is-active' : '', className ?? ''].filter(Boolean).join(' ')
    return (
      <Button
        ref={ref}
        type="button"
        variant="invisible"
        size="small"
        className={classes}
        {...rest}
      >
        {icon}
        {children}
        {children !== undefined && count !== undefined && ' '}
        {count !== undefined && (
          <span className="fbar-filter__n" hidden={count === 0}>
            {count}
          </span>
        )}
      </Button>
    )
  },
)
