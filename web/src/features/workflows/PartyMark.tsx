import { PlugIcon, SparklesIcon, UserIcon, ZapIcon } from '@keboola/design/icons'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { FlowLane } from '../../patterns/flowLayout'
import { identityByName } from '../../patterns/identityColors'

const GLYPH = {
  person: UserIcon,
  agent: SparklesIcon,
  plug: PlugIcon,
} as const

export function PartyMark({ lane }: { lane: FlowLane }) {
  if (lane.avatar) return <AgentAvatar seed={lane.avatar} size={20} />
  const Glyph = GLYPH[lane.glyph as keyof typeof GLYPH] ?? ZapIcon
  const main = lane.color ? identityByName(lane.color)?.main : undefined
  return (
    <span
      className="tw:inline-flex tw:size-5 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:text-muted-foreground"
      style={
        main
          ? { background: `color-mix(in oklab, ${main} 18%, transparent)`, color: main }
          : undefined
      }
    >
      <Glyph size={12} aria-hidden />
    </span>
  )
}
