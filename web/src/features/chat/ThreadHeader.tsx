import { Badge, Button, Tooltip } from '@keboola/design'
import type { ReactNode } from 'react'
import { NotebookIcon } from '@keboola/design/icons'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { PageHeader } from '../../patterns/PageHeader'
import { MEMORY_OFF_LABEL } from './memory'
import { ARTIFACT_BOUND_HINT, ARTIFACT_BOUND_LABEL, type SharedLine } from './agentIdentity'

export interface ThreadAgent {
  seed: string
  label: string
  isDefault: boolean
}

export const ThreadHeader = ({
  title,
  agent,
  artifactBound,
  shared,
  memoryOff,
  presence,
  menu,
  secondaryAction,
  onOpenAgent,
}: {
  title: string
  agent: ThreadAgent
  artifactBound: boolean
  shared: SharedLine | null
  memoryOff: boolean
  presence?: ReactNode
  menu: OverflowMenuItem[]
  secondaryAction?: ReactNode
  onOpenAgent?: (() => void) | null
}) => (
  <PageHeader
    title={title}
    media={{
      name: agent.label,
      seed: agent.seed,
      shape: 'avatar',
      node: (
        <AgentAvatar seed={agent.seed} size={32} kind={agent.isDefault ? 'default' : 'named'} />
      ),
    }}
    badges={
      <>
        {artifactBound ? (
          <Tooltip tooltip={ARTIFACT_BOUND_HINT}>
            <Badge color="gray-inverse">{ARTIFACT_BOUND_LABEL}</Badge>
          </Tooltip>
        ) : onOpenAgent ? (
          <Button
            variant="invisible"
            size="small"
            aria-label={`Open the ${agent.label} agent panel`}
            onClick={onOpenAgent}
          >
            <Badge color="gray-inverse">{agent.label}</Badge>
          </Button>
        ) : (
          <Badge color="gray-inverse">{agent.label}</Badge>
        )}
        {memoryOff && (
          <Badge color="gray-inverse">
            <NotebookIcon />
            {MEMORY_OFF_LABEL}
          </Badge>
        )}
        {presence}
      </>
    }
    subtitle={
      shared && !artifactBound ? (
        <>
          {`${shared.text} · `}
          <AppLink href={shared.href}>About</AppLink>
        </>
      ) : undefined
    }
    secondaryAction={secondaryAction}
    menu={menu.length > 0 ? menu : undefined}
    menuLabel="More actions"
  />
)
