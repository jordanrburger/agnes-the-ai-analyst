import { AppLink } from '../../patterns'
import { workflowPage } from './paths'
import { stepLabel } from './present'
import type { WorkflowShow } from './types'

export function AgentChangedDetail({
  id,
  instance,
  changes,
}: {
  id: string
  instance?: boolean | null
  changes: NonNullable<WorkflowShow['agent_changes']>
}) {
  return (
    <>
      {changes.map((change) => (
        <span key={change.step}>
          <AppLink
            href={`${workflowPage(id, instance)}?tab=diagram&step=${encodeURIComponent(change.step)}`}
          >
            {stepLabel(change.step, { title: change.step_title })}
          </AppLink>
          {change.agent_gone ? (
            ' lost its agent. '
          ) : (
            <>
              {' uses agent '}
              <AppLink href={`/agents?open=${encodeURIComponent(change.agent_id)}`}>
                {change.agent_name ?? 'Unnamed agent'}
              </AppLink>
              {', which was edited since this version was activated. '}
            </>
          )}
        </span>
      ))}
      The active version stops there until it is activated again.
    </>
  )
}
