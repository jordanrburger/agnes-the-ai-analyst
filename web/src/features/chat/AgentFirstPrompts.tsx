import { AgentAvatar } from '../../patterns/AgentAvatar'
import { SectionTitle } from '../../patterns/RecordTitle'
import { StarterList } from './StarterList'
import type { Starter, StarterRow } from './starters'

export const FIRST_PROMPT_LIMIT = 3

export const AgentFirstPrompts = ({
  agentId,
  isDefault = false,
  title,
  sub,
  row,
  loading,
  failure,
  disabled,
  onPick,
  onRetry,
}: {
  agentId: string
  isDefault?: boolean
  title: string
  sub: string | null
  row: StarterRow | null
  loading: boolean
  failure: string | null
  disabled: boolean
  onPick: (starter: Starter) => void
  onRetry: () => void
}) => (
  <section
    aria-label="Start with this agent"
    className="chat-gutter tw:mx-auto tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center"
    style={{ maxWidth: 784, marginBlock: 'auto' }}
  >
    <AgentAvatar seed={agentId} size={56} kind={isDefault ? 'default' : 'named'} />
    <SectionTitle variant="lead" className="tw:max-w-prose">
      {title}
    </SectionTitle>
    {sub && <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">{sub}</p>}
    <StarterList
      cards
      row={row && { ...row, starters: row.starters.slice(0, FIRST_PROMPT_LIMIT), note: null }}
      loading={loading}
      failure={failure}
      disabled={disabled}
      onPick={onPick}
      onRetry={onRetry}
    />
  </section>
)
