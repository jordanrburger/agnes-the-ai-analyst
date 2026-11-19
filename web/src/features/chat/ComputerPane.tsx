import { Button } from '@keboola/design'
import { Computer as ComputerIcon } from '@keboola/design/icons'
import { Note } from '../../patterns'
import { SidePanel } from '../../patterns/SidePanel'
import { ComputerDock } from '../computers/ComputerDock'
import type { ScreenFollow } from '../computers/ComputerScreen'
import { isAsleep, type Computer } from '../computers/model'

export const COMPUTER_PANE_BUTTON_ID = 'chat-computer-pane-open'

export const STARTING_COMPUTER_LABEL = 'Starting your computer…'

export const ComputerPane = ({
  computerId,
  follow,
  onClose,
  onBackToWaiting,
}: {
  computerId: string
  follow: ScreenFollow
  onClose: () => void
  onBackToWaiting?: () => void
}) => (
  <SidePanel
    docked
    open
    onOpenChange={(next) => {
      if (!next) onClose()
    }}
    title="Computer"
    closeLabel="Close the computer"
    footer={
      onBackToWaiting && (
        <Note
          tone="warn"
          heading="Waiting for your answer"
          actions={[{ label: 'Back to the conversation', onClick: onBackToWaiting }]}
        >
          The conversation needs your answer before the agent goes on.
        </Note>
      )
    }
  >
    <ComputerDock computerId={computerId} embedded follow={follow} />
  </SidePanel>
)

export const ComputerPaneButton = ({ open, onClick }: { open: boolean; onClick: () => void }) => (
  <Button
    id={COMPUTER_PANE_BUTTON_ID}
    variant="invisible"
    size="small"
    aria-label="Computer"
    aria-expanded={open}
    title="The computer this conversation works on"
    onClick={onClick}
  >
    <ComputerIcon aria-hidden />
    <span className="chat-thread-header__label">Computer</span>
  </Button>
)

export const usesTheBrowser = (tool: string): boolean => /(^|__)browser_[a-z_]+$/.test(tool)

export const computerIsStarting = (
  computer: Pick<Computer, 'status' | 'ready'> | undefined,
): boolean =>
  computer !== undefined &&
  (computer.status === 'starting' ||
    isAsleep(computer) ||
    (computer.status === 'running' && computer.ready === false))
