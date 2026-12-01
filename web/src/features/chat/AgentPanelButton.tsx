import { Button } from '@keboola/design'
import { PanelRight } from '@keboola/design/icons'

export const AGENT_PANEL_TOGGLE = '[data-agent-panel-toggle]'

export const AgentPanelButton = ({ open, onClick }: { open: boolean; onClick: () => void }) => (
  <Button
    data-agent-panel-toggle=""
    variant="invisible"
    size="icon-sm"
    aria-label="Agent panel"
    aria-expanded={open}
    onClick={onClick}
  >
    <PanelRight aria-hidden />
    <span className="chat-thread-header__label">Agent panel</span>
  </Button>
)
