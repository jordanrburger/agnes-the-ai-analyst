import { FactList, Note } from '../../patterns'
import type { StatementDraft } from './edit-statement'
import { StatementBody } from './StatementBody'

export interface StatementChangedNoteProps {
  latest: StatementDraft
  mine: StatementDraft
  onUseLatest: () => void
  onKeepMine: () => void
}

const wordingFacts = (latest: StatementDraft, mine: StatementDraft) => [
  ...(latest.title === mine.title
    ? []
    : [
        { label: 'Latest title', value: latest.title },
        { label: 'Your title', value: mine.title },
      ]),
  { label: 'Latest statement', value: <StatementBody statement={latest.statement} /> },
  { label: 'Your statement', value: <StatementBody statement={mine.statement} /> },
]

export function StatementChangedNote({
  latest,
  mine,
  onUseLatest,
  onKeepMine,
}: StatementChangedNoteProps) {
  return (
    <Note
      tone="warn"
      heading="This statement was changed while you had it open"
      actions={[
        { label: 'Use the latest', onClick: onUseLatest },
        { label: 'Keep mine', onClick: onKeepMine },
      ]}
    >
      Someone saved a new wording. Pick the one to approve; your note stays.
      <FactList layout="columns" facts={wordingFacts(latest, mine)} />
    </Note>
  )
}
