import { Badge, Button } from '@keboola/design'
import { FactList, type DetailSection, type Fact } from '../../patterns'
import { JobPanel } from './JobPanel'
import {
  backendBadgeColor,
  friendlyBackend,
  isNotYetSupported,
  transitionLabel,
} from './transitions'
import type { DbJobStatus, DbState } from './types'
import { StateView } from '../../patterns/StateView'

function statusFacts(state: DbState): Fact[] {
  const facts: Fact[] = [
    {
      label: 'Backend',
      value: (
        <Badge color={backendBadgeColor(state.backend)}>{friendlyBackend(state.backend)}</Badge>
      ),
    },
    { label: 'URL', value: state.url_redacted || '— (DuckDB file on the VM, no URL)' },
  ]
  if (state.applier_last_tick_age_s != null) {
    facts.push({ label: 'Host applier', value: `last tick ${state.applier_last_tick_age_s}s ago` })
  }
  return facts
}

export function statusSection(state: DbState): DetailSection {
  return {
    id: 'db-status',
    title: 'Current state',
    body: <FactList facts={statusFacts(state)} />,
  }
}

export interface MigrateSectionContext {
  jobId: string | null
  job: DbJobStatus | undefined
  cancelling: boolean
  onTransitionClick: (target: string) => void
  onCancel: () => void
  onDismiss: () => void
}

export function migrateSection(state: DbState, ctx: MigrateSectionContext): DetailSection {
  const migrating = ctx.jobId !== null
  const hasTransitions = state.allowed_transitions.length > 0
  return {
    id: 'db-migrate',
    title: 'Migrate to another backend',
    meta:
      !migrating && hasTransitions
        ? 'Pick a target to start a migration. The host applier will copy data, restart the ' +
          'app on the new backend, and verify row counts. Progress shows below.'
        : undefined,
    body: migrating ? (
      ctx.job ? (
        <JobPanel
          job={ctx.job}
          cancelling={ctx.cancelling}
          onCancel={ctx.onCancel}
          onDismiss={ctx.onDismiss}
        />
      ) : (
        <StateView state="loading" message="Loading migration status…" />
      )
    ) : !hasTransitions ? (
      <p>
        No transitions available from <code>{state.backend}</code> — this is a terminal state.
      </p>
    ) : (
      <div className="tw:flex tw:flex-wrap tw:gap-3">
        {state.allowed_transitions.map((target) => (
          <Button
            key={target}
            type="button"
            variant="primary"
            disabled={isNotYetSupported(target)}
            title={
              isNotYetSupported(target)
                ? 'Reserved in the state machine, not yet implemented by the migrator.'
                : undefined
            }
            onClick={() => ctx.onTransitionClick(target)}
          >
            {transitionLabel(state.backend, target)}
          </Button>
        ))}
      </div>
    ),
  }
}

export function rulesSection(): DetailSection {
  return {
    id: 'db-rules',
    title: 'Allowed transitions',
    body: (
      <ul>
        <li>
          <code>duckdb → side-car</code> — first cutover to in-container Postgres.
        </li>
        <li>
          <code>duckdb → cloud</code> — first cutover, skipping side-car.
        </li>
        <li>
          <code>side-car → cloud</code> — graduate from container to managed Postgres.
        </li>
        <li>
          <code>cloud → side-car</code> — move back to container (DR, cost, or retiring the managed
          instance).
        </li>
        <li>
          <strong>No path back to DuckDB yet.</strong> The state machine documents reverse migration
          (<code>side_car</code>/<code>cloud</code> → <code>duckdb</code>) and the platform supports
          multi-destination transitions in either direction, but the migrator does not implement it
          — <code>POST /api/admin/db/migrate</code> answers 501. Until it lands, treat the DuckDB
          file as the recovery backup rather than a writable target.
        </li>
      </ul>
    ),
  }
}
