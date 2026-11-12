import { PersonAvatar } from '../../../patterns/PersonAvatar'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import type { MentionOption } from './mentions'

export const MentionRow = ({ option, agentId }: { option: MentionOption; agentId: string }) => (
  <span className="tw:flex tw:w-full tw:items-center tw:gap-2">
    {option.kind === 'agent' ? (
      <AgentAvatar seed={agentId} size={20} />
    ) : (
      <PersonAvatar aria-hidden size={20} user={{ name: option.label, email: option.detail }} />
    )}
    <span className="tw:truncate tw:font-medium" title={option.label}>
      {option.label}
    </span>
    <span
      className="tw:truncate tw:text-xs tw:text-muted-foreground"
      title={`@${option.handle}`}
    >{`@${option.handle}`}</span>
    <span className="tw:ml-auto tw:shrink-0 tw:text-xs tw:text-muted-foreground">
      {option.disabled && option.reason
        ? option.reason
        : option.kind === 'agent'
          ? 'Agent'
          : 'Person'}
    </span>
  </span>
)
