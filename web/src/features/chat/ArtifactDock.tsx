import { useCallback, useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { KindTile } from '../../patterns/KindTile'
import { SidePanel } from '../../patterns/SidePanel'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { Segmented } from '../../patterns/Segmented'
import { dockTitle } from './artifactTarget'
import { isDockMode } from './artifactSelection'
import { NearbyArtifacts } from './NearbyArtifacts'
import type { ArtifactDock as Dock } from './useArtifactDock'

const MODES = [
  { value: 'off', label: 'Off', hint: 'Do not select anything' },
  { value: 'text', label: 'Text', hint: 'Select a passage of text' },
  { value: 'pick', label: 'Pick', hint: 'Click an element or a chart' },
  { value: 'region', label: 'Region', hint: 'Drag a box around part of the document' },
] as const

type DockTab = 'document' | 'nearby'

export const ArtifactDock = ({
  dock,
  open,
  onHide,
  api,
  nearbyOn,
}: {
  dock: Dock
  open: boolean
  onHide: () => void
  api: ApiClient
  nearbyOn: boolean
}) => {
  const [tab, setTab] = useState<DockTab>('document')
  const [nearbyGone, setNearbyGone] = useState(false)
  const ref = dock.target?.ref ?? ''
  const nearby = nearbyOn && !nearbyGone && ref !== ''
  const shown: DockTab = nearby ? tab : 'document'
  const documentShown = shown === 'document'
  const player = useEmbedPlayer({
    enabled: artifactEmbedsOn() && documentShown,
    readerOrigin: dock.readerOrigin,
  })
  const { setFrameShown } = dock
  useEffect(() => {
    setFrameShown(documentShown)
  }, [documentShown, setFrameShown])
  const turnOff = useCallback(() => {
    setNearbyGone(true)
    setTab('document')
  }, [])
  return (
    <>
      <SidePanel
        docked
        open={open}
        onOpenChange={(next) => {
          if (!next) onHide()
        }}
        title={dockTitle(dock.target)}
        closeLabel="Hide the artifact"
        {...(nearby
          ? {
              lead: <KindTile kind="page" size={24} />,
              tabs: {
                label: 'Artifact view',
                value: shown,
                onChange: (next: string) => setTab(next === 'nearby' ? 'nearby' : 'document'),
                items: [
                  { value: 'document', label: 'Document' },
                  { value: 'nearby', label: 'Nearby artifacts' },
                ],
              },
            }
          : {})}
      >
        {shown === 'nearby' && (
          <NearbyArtifacts key={ref} api={api} artifactRef={ref} onOff={turnOff} />
        )}
        <div
          className={
            documentShown ? 'tw:flex tw:h-full tw:min-h-0 tw:flex-col tw:gap-3' : 'tw:hidden'
          }
        >
          <div className="tw:flex tw:items-center tw:gap-2">
            <span className="tw:text-sm tw:text-muted-foreground">Select:</span>
            <Segmented
              type="single"
              size="small"
              aria-label="Select"
              value={dock.mode}
              onValueChange={(next) => {
                if (isDockMode(next)) dock.setMode(next)
              }}
            >
              {MODES.map((mode) => (
                <Segmented.Item key={mode.value} value={mode.value} title={mode.hint}>
                  {mode.label}
                </Segmented.Item>
              ))}
            </Segmented>
          </div>
          {dock.status && (
            <p role="status" className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {dock.status}
            </p>
          )}
          {dock.src && (
            <iframe
              key={dock.frameKey}
              ref={player.frameRef('dock', dock.frameRef)}
              src={dock.src}
              title="Docked artifact"
              sandbox="allow-scripts"
              referrerPolicy="no-referrer"
              className="tw:min-h-0 tw:w-full tw:flex-1 tw:rounded-md tw:border tw:border-border"
            />
          )}
        </div>
      </SidePanel>
      {documentShown && <EmbedPlayerDialog player={player} />}
    </>
  )
}
