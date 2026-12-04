import { Suspense, createContext, lazy, useContext, useState, type ReactNode } from 'react'
import { StateView } from '../../patterns/StateView'
import { SidePanel } from '../../patterns/SidePanel'
import type { homeDashboardApi } from './api'
import type { PanelItem } from './DayPanel'

const DayPanel = lazy(() => import('./DayPanel'))

type Client = ReturnType<typeof homeDashboardApi>

interface Opened {
  item: PanelItem
  prepare: boolean
  from: HTMLElement | null
}

const DayPanelContext = createContext<((item: PanelItem, prepare?: boolean) => void) | null>(null)

export function useOpenDayItem() {
  return useContext(DayPanelContext)
}

export function DayPanelProvider({ client, children }: { client: Client; children: ReactNode }) {
  const [opened, setOpened] = useState<Opened | null>(null)
  const open = (item: PanelItem, prepare = false) =>
    setOpened({
      item,
      prepare,
      from: document.activeElement instanceof HTMLElement ? document.activeElement : null,
    })
  const close = () => {
    const from = opened?.from
    setOpened(null)
    if (from) setTimeout(() => from.isConnected && from.focus())
  }
  return (
    <DayPanelContext.Provider value={open}>
      {children}
      {opened && (
        <Suspense
          fallback={
            <SidePanel open title={opened.item.title} onOpenChange={(open) => !open && close()}>
              <StateView state="loading" message="Loading details" />
            </SidePanel>
          }
        >
          <DayPanel
            key={opened.item.id}
            client={client}
            item={opened.item}
            prepare={opened.prepare}
            onClose={close}
          />
        </Suspense>
      )}
    </DayPanelContext.Provider>
  )
}
