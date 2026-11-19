import { SidePanel } from '../../patterns'
import type { PanelTab } from './slots'
import type { TopBarPanel } from './TopBar'

export function panelToggles({
  tabs,
  open,
  active,
  openCount,
  pageCount,
  onShow,
  onClose,
}: {
  tabs: PanelTab[]
  open: boolean
  active: string
  openCount?: number
  pageCount?: number
  onShow: (value: string) => void
  onClose: () => void
}): TopBarPanel[] {
  const shown = (tabs.find((tab) => tab.value === active) ?? tabs[0])?.value
  return tabs.map((tab) => {
    const pressed = open && shown === tab.value
    const kind: TopBarPanel['kind'] =
      tab.value === 'comments' || tab.value === 'pages' || tab.value === 'space'
        ? tab.value
        : 'assistant'
    return {
      kind,
      open: pressed,
      count: kind === 'comments' ? openCount : kind === 'pages' ? pageCount : undefined,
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
      footer={current.footer}
      onOpenChange={(next) => !next && onClose()}
    >
      {current.body}
    </SidePanel>
  )
}
