import { Button } from '@keboola/design'
import { PanelRight } from '@keboola/design/icons'

export const AGENT_PANEL_BUTTON_ID = 'chat-agent-panel-open'

export const AgentPanelButton = ({ open, onClick }: { open: boolean; onClick: () => void }) => (
  <Button
    id={AGENT_PANEL_BUTTON_ID}
    variant="invisible"
    size="small"
    aria-label="Agent panel"
    aria-expanded={open}
    onClick={onClick}
  >
    <PanelRight aria-hidden />
    <span className="chat-thread-header__label">Agent panel</span>
  </Button>
)
