import { SidePanel } from '../../patterns/SidePanel'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { Segmented } from '../../patterns/Segmented'
import { dockTitle } from './artifactTarget'
import { isDockMode } from './artifactSelection'
import type { ArtifactDock as Dock } from './useArtifactDock'

const MODES = [
  { value: 'off', label: 'Off', hint: 'Do not select anything' },
  { value: 'text', label: 'Text', hint: 'Select a passage of text' },
  { value: 'pick', label: 'Pick', hint: 'Click an element or a chart' },
  { value: 'region', label: 'Region', hint: 'Drag a box around part of the document' },
] as const

export const ArtifactDock = ({
  dock,
  open,
  onHide,
}: {
  dock: Dock
  open: boolean
  onHide: () => void
}) => {
  const player = useEmbedPlayer({ enabled: artifactEmbedsOn(), readerOrigin: dock.readerOrigin })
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
      >
        <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col tw:gap-3">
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
              ref={player.frameRef('dock', dock.src, dock.frameRef)}
              src={dock.src}
              title="Docked artifact"
              sandbox="allow-scripts"
              referrerPolicy="no-referrer"
              className="tw:min-h-0 tw:w-full tw:flex-1 tw:rounded-md tw:border tw:border-border"
            />
          )}
        </div>
      </SidePanel>
      <EmbedPlayerDialog player={player} />
    </>
  )
}
