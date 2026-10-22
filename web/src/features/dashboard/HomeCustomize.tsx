import { Button } from '@keboola/design'
import { LandingArrangeBar, LandingCustomize } from '../../patterns'
import type { ConnectionSource } from '../my-connections/api'
import { DEFAULT_LAYOUT, customizeGroups, moved, toggled, type HomeLayout } from './homeLayout'

export function HomeCustomize({
  open,
  onOpenChange,
  layout,
  onChange,
  connections,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  layout: HomeLayout
  onChange: (layout: HomeLayout) => void
  connections: ConnectionSource[] | null | undefined
}) {
  return (
    <LandingCustomize
      open={open}
      onOpenChange={onOpenChange}
      title="Customize Home"
      groups={customizeGroups(layout, connections)}
      onToggle={(key, on) => onChange(toggled(layout, key, on))}
      onMove={(key, to) => onChange(moved(layout, key, to))}
      footer={
        <Button variant="secondary" onClick={() => onChange(DEFAULT_LAYOUT)}>
          Reset to default
        </Button>
      }
    />
  )
}

export function CustomizeLink({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="invisible" size="small" onClick={onClick}>
      Customize
    </Button>
  )
}

export function HomeArrangeBar({
  onSections,
  onReset,
  onDone,
}: {
  onSections: () => void
  onReset: () => void
  onDone: () => void
}) {
  return (
    <LandingArrangeBar
      title="Arranging Home"
      hint="Drag a section by its handle, or make it half or full width"
    >
      <Button variant="invisible" size="small" onClick={onReset}>
        Reset
      </Button>
      <Button variant="secondary" size="small" onClick={onSections}>
        Show or hide
      </Button>
      <Button variant="primary" size="small" onClick={onDone}>
        Done
      </Button>
    </LandingArrangeBar>
  )
}
