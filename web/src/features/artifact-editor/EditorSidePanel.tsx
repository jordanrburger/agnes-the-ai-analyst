import { SidePanel } from '../../patterns'
import type { PanelTab } from './slots'
import type { TopBarPanel } from './TopBar'

export function panelToggles({
  tabs,
  open,
  active,
  openCount,
  onShow,
  onClose,
}: {
  tabs: PanelTab[]
  open: boolean
  active: string
  openCount?: number
  onShow: (value: string) => void
  onClose: () => void
}): TopBarPanel[] {
  const shown = (tabs.find((tab) => tab.value === active) ?? tabs[0])?.value
  return tabs.map((tab) => {
    const pressed = open && shown === tab.value
    const comments = tab.value === 'comments'
    return {
      kind: comments ? 'comments' : 'assistant',
      open: pressed,
      count: comments ? openCount : undefined,
      onToggle: () => (pressed ? onClose() : onShow(tab.value)),
    }
  })
}

export function EditorSidePanel({
  tabs,
  active,
  onClose,
}: {
  tabs: PanelTab[]
  active: string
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
    >
      {current.body}
    </SidePanel>
  )
}
