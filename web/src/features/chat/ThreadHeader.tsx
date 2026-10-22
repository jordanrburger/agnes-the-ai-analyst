import { Badge } from '@keboola/design'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { PageHeader } from '../../patterns/PageHeader'

export interface ThreadAgent {
  seed: string
  label: string
  isDefault: boolean
}

export const ThreadHeader = ({ title, agent }: { title: string; agent: ThreadAgent }) => (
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
    badges={<Badge color="gray-inverse">{agent.label}</Badge>}
  />
)
