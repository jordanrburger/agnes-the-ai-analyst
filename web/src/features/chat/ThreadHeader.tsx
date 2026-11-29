import { Badge, Button, Tooltip } from '@keboola/design'
import type { ReactNode } from 'react'
import { ChevronLeftIcon, NotebookIcon } from '@keboola/design/icons'
import { AppLink } from '../../patterns/AppLink'
import { ChatAgentChip, ChatThreadHeader } from '../../patterns'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { MEMORY_OFF_LABEL } from './memory'
import { ARTIFACT_BOUND_HINT, ARTIFACT_BOUND_LABEL, type SharedLine } from './agentIdentity'

export const BackToAgents = ({ onBack }: { onBack: () => void }) => (
  <Tooltip tooltip="Back to agents" triggerAsChild>
    <Button
      type="button"
      variant="invisible"
      size="icon"
      aria-label="Back to agents"
      onClick={onBack}
    >
      <ChevronLeftIcon aria-hidden size={20} />
    </Button>
  </Tooltip>
)

export interface ThreadAgent {
  seed: string
  label: string
  isDefault: boolean
}

export const ThreadHeader = ({
  leading,
  title,
  agent,
  artifactBound,
  shared,
  unavailableTools,
  memoryOff,
  menu,
  secondaryAction,
  panelToggle,
  onOpenAgent,
  agentHref,
  askedIn,
  titleOpensAgent = false,
  showChip = true,
  status,
}: {
  leading?: ReactNode
  title: string
  agent: ThreadAgent
  artifactBound: boolean
  shared: SharedLine | null
  unavailableTools?: string | null
  memoryOff: boolean
  menu: OverflowMenuItem[]
  secondaryAction?: ReactNode
  panelToggle?: ReactNode
  onOpenAgent?: (() => void) | null
  agentHref?: string | null
  askedIn?: { title: string; href: string } | null
  titleOpensAgent?: boolean
  showChip?: boolean
  status?: ReactNode
}) => (
  <ChatThreadHeader
    leading={leading}
    title={title}
    onTitleClick={titleOpensAgent ? (onOpenAgent ?? undefined) : undefined}
    openTitleLabel={`Open the ${agent.label} agent panel`}
    chip={
      !showChip ? undefined : artifactBound ? (
        <Tooltip tooltip={ARTIFACT_BOUND_HINT}>
          <Badge color="gray-inverse">{ARTIFACT_BOUND_LABEL}</Badge>
        </Tooltip>
      ) : (
        <ChatAgentChip
          agent={agent}
          onOpen={onOpenAgent ?? undefined}
          href={agentHref ?? undefined}
          openLabel={
            agentHref ? `Open the ${agent.label} agent` : `Open the ${agent.label} agent panel`
          }
        />
      )
    }
    badges={
      <>
        {memoryOff && (
          <Badge color="gray-inverse">
            <NotebookIcon />
            {MEMORY_OFF_LABEL}
          </Badge>
        )}
        {askedIn && (
          <AppLink href={askedIn.href} className="chat-asked-in" externalMark={false}>
            <Badge color="gray-inverse">{`Asked in ${askedIn.title}`}</Badge>
          </AppLink>
        )}
      </>
    }
    sub={
      shared && !artifactBound ? (
        <>
          {`${shared.text} · `}
          <AppLink href={shared.href}>About</AppLink>
          {unavailableTools && (
            <>
              {' · '}
              <AppLink href={shared.href}>{unavailableTools}</AppLink>
            </>
          )}
        </>
      ) : (
        (status ?? undefined)
      )
    }
    actions={secondaryAction}
    menu={menu}
    panelToggle={panelToggle}
  />
)
