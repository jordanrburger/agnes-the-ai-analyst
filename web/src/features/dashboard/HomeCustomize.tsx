import { Button, Popover } from '@keboola/design'
import { Check, LayoutDashboard, RotateCcw, SlidersHorizontal } from '@keboola/design/icons'
import { LandingArrangeBar, LandingToggles } from '../../patterns'
import { usePointerOpen } from '../../patterns/triggerFocus'
import type { ConnectionSource } from '../my-connections/api'
import { todaySources, toggled, type HomeLayout } from './homeLayout'

export function CustomizeLink({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="invisible" size="small" onClick={onClick}>
      <LayoutDashboard size={16} aria-hidden />
      Customize
    </Button>
  )
}

export function TodaySources({
  layout,
  onChange,
  connections,
}: {
  layout: HomeLayout
  onChange: (layout: HomeLayout) => void
  connections: ConnectionSource[] | null | undefined
}) {
  const focus = usePointerOpen()
  return (
    <Popover>
      <Popover.Trigger asChild>
        <Button variant="invisible" size="small" {...focus.triggerProps}>
          <SlidersHorizontal size={14} aria-hidden />
          Sources
        </Button>
      </Popover.Trigger>
      <Popover.Content
        align="end"
        collisionPadding={16}
        className="tw:w-80 tw:p-4"
        onCloseAutoFocus={focus.onCloseAutoFocus}
      >
        <p className="tw:m-0 tw:mb-1 tw:text-sm tw:font-medium">Show in Today</p>
        <LandingToggles
          label="Show in Today"
          items={todaySources(layout, connections)}
          onToggle={(key, on) => onChange(toggled(layout, key, on))}
        />
      </Popover.Content>
    </Popover>
  )
}

export function HomeArrangeBar({ onReset, onDone }: { onReset: () => void; onDone: () => void }) {
  return (
    <LandingArrangeBar
      title="Arranging Home"
      hint="Drag sections and numbers by their handles, hide what you don’t need"
    >
      <Button variant="invisible" size="small" aria-label="Reset layout" onClick={onReset}>
        <RotateCcw size={14} aria-hidden />
        <span className="landing-arrange-bar__label">Reset</span>
      </Button>
      <Button variant="primary" size="small" onClick={onDone}>
        <Check size={14} aria-hidden />
        Done
      </Button>
    </LandingArrangeBar>
  )
}
