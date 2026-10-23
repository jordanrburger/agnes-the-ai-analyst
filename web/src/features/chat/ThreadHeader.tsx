import { Badge, Tooltip } from '@keboola/design'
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
  menu,
}: {
  title: string
  agent: ThreadAgent
  artifactBound: boolean
  shared: SharedLine | null
  memoryOff: boolean
  menu: OverflowMenuItem[]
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
        ) : (
          <Badge color="gray-inverse">{agent.label}</Badge>
        )}
        {memoryOff && (
          <Badge color="gray-inverse">
            <NotebookIcon />
            {MEMORY_OFF_LABEL}
          </Badge>
        )}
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
    menu={menu.length > 0 ? menu : undefined}
    menuLabel="More actions"
  />
)
