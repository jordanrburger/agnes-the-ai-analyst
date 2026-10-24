import { Button } from '@keboola/design'

export const AGENT_PANEL_BUTTON_ID = 'chat-agent-panel-open'

export const AgentPanelButton = ({ open, onClick }: { open: boolean; onClick: () => void }) => (
  <Button id={AGENT_PANEL_BUTTON_ID} variant="secondary" aria-expanded={open} onClick={onClick}>
    Agent panel
  </Button>
)
