import { Button, Checkbox, MessageBubble } from '@keboola/design'
import { useState } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { StackCandidate } from './addCommand'
import { gapReason } from './gapResolver'

export const GapResolverCard = ({
  candidates,
  seed,
  onAdd,
}: {
  candidates: readonly StackCandidate[]
  seed: string
  onAdd: (picks: readonly StackCandidate[]) => Promise<boolean>
}) => {
  const [picked, setPicked] = useState<ReadonlySet<string>>(
    () => new Set(candidates.map((c) => c.id)),
  )
  const [adding, setAdding] = useState(false)
  const toggle = (id: string, on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  const first = candidates[0]
  return (
    <MessageBubble
      variant="assistant"
      avatar={<AgentAvatar seed={seed} size={24} kind="default" />}
    >
      <section aria-label="Recommended for your question" className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0 tw:text-sm tw:font-semibold">Recommended for your question</p>
        {candidates.map((candidate) => (
          <Checkbox
            key={candidate.id}
            checked={picked.has(candidate.id)}
            disabled={adding}
            onCheckedChange={(on) => toggle(candidate.id, on === true)}
            description={candidate.description ?? undefined}
          >
            {`${candidate.name || candidate.id} — ${gapReason(candidate)}`}
          </Checkbox>
        ))}
        <Button
          className="tw:self-start"
          size="small"
          disabled={adding}
          disabledReason={picked.size === 0 ? 'Pick at least one source.' : undefined}
          onClick={() => {
            setAdding(true)
            void onAdd(candidates.filter((c) => picked.has(c.id))).then((added) => {
              if (!added) setAdding(false)
            })
          }}
        >
          {adding ? 'Adding…' : 'Add & answer my question'}
        </Button>
        {first && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            Prefer to type? Just tell me — e.g. <code>add {first.name || first.id}</code>.
          </p>
        )}
      </section>
    </MessageBubble>
  )
}
