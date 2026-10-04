import { ResultDialog } from '../../../patterns'
import type { AccessView, FinanceAccess } from '../api/access'
import { controlChanges } from '../ui'
import { AtStake } from './AtStake'
import { accessControlState } from './model'

export interface AccessResultDialogProps {
  title: string
  before: FinanceAccess
  after: AccessView
  onClose: () => void
}

export function AccessResultDialog({ title, before, after, onClose }: AccessResultDialogProps) {
  const changes = controlChanges(
    accessControlState(before, before.group_names),
    accessControlState(after, before.group_names),
  )
  return (
    <ResultDialog title={title} onClose={onClose}>
      <div role="status" className="tw:flex tw:flex-col tw:gap-3">
        <section aria-label="What changed" className="tw:flex tw:flex-col tw:gap-1">
          <strong>What changed</strong>
          {changes.length === 0 ? (
            <span>Nothing changed</span>
          ) : (
            <dl
              className="tw:grid tw:gap-x-3 tw:gap-y-1 tw:m-0"
              style={{ gridTemplateColumns: 'auto auto auto auto' }}
            >
              {changes.map((change) => (
                <div key={change.field} className="tw:contents">
                  <dt>{change.field}</dt>
                  <dd className="tw:m-0 tw:text-muted-foreground">{change.before}</dd>
                  <dd className="tw:m-0" aria-hidden="true">
                    →
                  </dd>
                  <dd className="tw:m-0">{change.after}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
        <AtStake access={after} />
      </div>
    </ResultDialog>
  )
}
