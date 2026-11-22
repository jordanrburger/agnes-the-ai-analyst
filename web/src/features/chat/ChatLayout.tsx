import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useLookNext } from '../../patterns/look'
import { useNarrow } from '../../patterns/useNarrow'
import { useConversationActive } from '../agent-conversation/host'
import { useRailHold } from '../agents-list/useRailHold'
import type { SidePaneKind } from './useSidePane'

const PREVIEWS: ReadonlySet<SidePaneKind> = new Set(['artifact', 'deck', 'app'])
const RAIL_FOLD_QUERY = '(max-width: 1279px)'

type PaneSize = number | string

const resized = new Map<SidePaneKind, PaneSize>()

const paneSize = (kind: SidePaneKind): PaneSize =>
  resized.get(kind) ?? (PREVIEWS.has(kind) ? '50' : 400)

const paneMin = (kind: SidePaneKind): PaneSize => (PREVIEWS.has(kind) ? '30' : 320)

export const ChatLayout = ({
  side,
  sideKind,
  children,
}: {
  side: ReactNode
  sideKind: SidePaneKind | null
  children: ReactNode
}) => {
  const next = useLookNext()
  const phone = useNarrow()
  const foldRail = useNarrow(RAIL_FOLD_QUERY)
  const group = useRef<HTMLDivElement>(null)
  const active = useConversationActive()
  const docked = phone ? null : sideKind
  const [folded, setFolded] = useState(false)
  useEffect(() => {
    if (!next || docked === null || !foldRail) setFolded(false)
    else if (PREVIEWS.has(docked)) setFolded(true)
  }, [next, docked, foldRail])
  useRailHold(folded && active)
  return (
    <>
      <ResizablePanelGroup
        orientation="horizontal"
        className="tw:min-h-0 tw:flex-1"
        elementRef={group}
        onLayoutChanged={(layout, meta) => {
          if (!next || docked === null || !meta.isUserInteraction) return
          const percent = layout[`chat-side-${docked}`]
          if (percent === undefined) return
          const width = group.current?.getBoundingClientRect().width ?? 0
          resized.set(
            docked,
            PREVIEWS.has(docked) || width === 0
              ? String(percent)
              : Math.round((percent / 100) * width),
          )
        }}
      >
        <ResizablePanel id="chat-main" minSize="35">
          <div
            className="chat-layout__main tw:flex tw:h-full tw:min-h-0 tw:flex-col tw:overflow-hidden"
            data-beside={next && docked ? '' : undefined}
          >
            {children}
          </div>
        </ResizablePanel>
        {docked && next && (
          <>
            <ResizableHandle key={`${docked}-handle`} />
            <ResizablePanel
              key={docked}
              id={`chat-side-${docked}`}
              defaultSize={paneSize(docked)}
              minSize={paneMin(docked)}
            >
              <div className="chat-layout__side tw:h-full tw:overflow-hidden tw:px-4 tw:py-4">
                {side}
              </div>
            </ResizablePanel>
          </>
        )}
        {docked && !next && (
          <>
            <ResizableHandle />
            <ResizablePanel id="chat-side" defaultSize="42" minSize="26">
              <div className="tw:h-full tw:overflow-hidden tw:px-4 tw:py-4">{side}</div>
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
      {phone && side}
    </>
  )
}
