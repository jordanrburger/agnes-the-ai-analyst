import { SidePanel } from '../../patterns'
import type { PanelTab } from './slots'

export function EditorSidePanel({
  tabs,
  active,
  onActive,
  onClose,
}: {
  tabs: PanelTab[]
  active: string
  onActive: (value: string) => void
  onClose: () => void
}) {
  const current = tabs.find((tab) => tab.value === active) ?? tabs[0]
  if (!current) return null
  return (
    <SidePanel
      docked
      fill={current.fill}
      open
      title={current.title ?? current.label}
      onOpenChange={(next) => !next && onClose()}
      tabs={
        tabs.length > 1
          ? {
              label: 'Side panel',
              value: current.value,
              onChange: onActive,
              items: tabs.map(({ value, label, flag }) => ({ value, label, flag })),
            }
          : undefined
      }
    >
      {current.body}
    </SidePanel>
  )
}
