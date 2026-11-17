import { Button, SearchInput } from '@keboola/design'
import { useState } from 'react'
import { DialogShell, ListRow, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { ownerMeta, type HandoffCandidate } from '../agent-handoffs/permissionsApi'

const SEARCH_ID = 'handoff-picker-search'

const matching = (candidates: readonly HandoffCandidate[], query: string) =>
  candidates.filter((c) => matchesAllTerms([c.name, c.owner ?? ''], query))

export const HandoffPickerDialog = ({
  agentName,
  candidates,
  onPick,
  onClose,
}: {
  agentName: string
  candidates: readonly HandoffCandidate[]
  onPick: (candidate: HandoffCandidate) => Promise<void>
  onClose: () => void
}) => {
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const rows = matching(candidates, query)

  const pick = (candidate: HandoffCandidate) => {
    setBusy(true)
    setError('')
    onPick(candidate).then(
      () => {
        setBusy(false)
        onClose()
      },
      () => {
        setBusy(false)
        setError('That didn’t work. Try again.')
      },
    )
  }

  return (
    <DialogShell
      open
      title={`Let ${agentName} hand off to`}
      body="It hands work to the agent you pick without asking, in runs nobody watches too."
      onDismiss={onClose}
      initialFocusId={SEARCH_ID}
      error={error}
      actions={
        <Button type="button" variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <SearchInput
        id={SEARCH_ID}
        aria-label="Find an agent"
        placeholder="Find an agent"
        value={query}
        disableDebounce
        onValueChange={setQuery}
      />
      {candidates.length === 0 && (
        <StateView state="empty" message="There are no other agents it could hand work to." />
      )}
      {candidates.length > 0 && rows.length === 0 && (
        <StateView state="empty" message="No agent matches that." />
      )}
      <div className="tw:flex tw:flex-col">
        {rows.map((candidate) => (
          <ListRow
            key={candidate.id}
            size="large"
            mark={<AgentAvatar seed={candidate.id} size={32} />}
            title={candidate.name}
            meta={ownerMeta(candidate.owner)}
            disabled={busy}
            onClick={() => pick(candidate)}
          />
        ))}
      </div>
    </DialogShell>
  )
}
