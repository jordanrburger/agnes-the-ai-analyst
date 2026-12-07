import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  ActivityList,
  CodeBlock,
  LoadFailed,
  momentText,
  Note,
  StateView,
  type ActivityItem,
} from '../../patterns'
import type { PolicyClient, PolicyRevision } from './policyApi'
import { policyAuditEntry, policyAuditRows, revisionSummary } from './policyModel'

const DIFF_LINES = 400

function tooLong(sql: string): boolean {
  return sql.split('\n').length > DIFF_LINES
}

function changeNote(revision: PolicyRevision, previous: PolicyRevision | undefined): string | null {
  if (!previous) return null
  const notes: string[] = []
  if ((revision.policy_sql ?? '') === (previous.policy_sql ?? '') && !revision.cleared)
    notes.push('SQL unchanged.')
  if (revision.policy_mapping !== previous.policy_mapping)
    notes.push(
      `Use as input for other tables' policies: ${previous.policy_mapping ? 'on' : 'off'} → ${revision.policy_mapping ? 'on' : 'off'}.`,
    )
  return notes.length > 0 ? notes.join(' ') : null
}

export function PolicyHistory({
  tableId,
  client,
  storedSql,
  onRestore,
}: {
  tableId: string
  client: PolicyClient
  storedSql: string
  onRestore: (revision: PolicyRevision) => void
}) {
  const [open, setOpen] = useState<string | null>(null)
  const history = useQuery({
    queryKey: ['admin-tables', 'policy', tableId, 'revisions'],
    queryFn: () => client.revisions(tableId),
    retry: false,
  })
  if (history.isPending) return <StateView state="loading" message="Loading policy history…" />
  if (history.isError) {
    const postgresOnly = history.error instanceof ApiError && history.error.status === 501
    if (postgresOnly) return <AuditFallback tableId={tableId} client={client} />
    return <LoadFailed what="the policy history" query={history} />
  }
  const { revisions, count } = history.data
  if (revisions.length === 0)
    return (
      <StateView
        state="empty"
        message="No saved versions yet. Each time a policy is saved or cleared, the version is kept here."
      />
    )
  return (
    <>
      <ActivityList
        search={{
          debt: 'Loads only the ten newest policy versions; the revisions endpoint has no search over older ones.',
        }}
        label="Saved versions of this policy"
        layout="table"
        columns={['Change', 'By', 'Saved']}
        items={revisions.map((revision, index): ActivityItem => {
          const previous = revisions[index + 1]
          const id = String(revision.id)
          const note = changeNote(revision, previous)
          const sql = revision.policy_sql ?? ''
          return {
            id,
            tone: 'nothing-new',
            title: revisionSummary(revision),
            outcome: revision.saved_by ?? 'unknown',
            when: momentText(revision.saved_at, new Date(), { withDay: true }),
            current: index === 0 && sql === storedSql,
            open: open === id,
            onToggle: () => setOpen(open === id ? null : id),
            actions: revision.cleared
              ? []
              : [{ label: 'Restore', onClick: () => onRestore(revision) }],
            panel: (
              <>
                {note ? <Note tone="neutral">{note}</Note> : null}
                {revision.cleared ? null : tooLong(sql) || tooLong(previous?.policy_sql ?? '') ? (
                  <>
                    <Note tone="neutral">
                      This version is too long to compare here, so it is shown in full.
                    </Note>
                    <CodeBlock label="Policy SQL" code={sql} />
                  </>
                ) : (
                  <CodeBlock
                    label={previous ? 'Changes since the previous version' : 'Policy SQL'}
                    code={sql}
                    compareTo={previous ? (previous.policy_sql ?? '') : undefined}
                    tooLarge="Too many lines to compare here. Restore this version to read it in full."
                  />
                )}
              </>
            ),
          }
        })}
      />
      {count > revisions.length ? (
        <Note tone="neutral">{`Showing the ${revisions.length} most recent of ${count} saved versions.`}</Note>
      ) : null}
    </>
  )
}

function AuditFallback({ tableId, client }: { tableId: string; client: PolicyClient }) {
  const audit = useQuery({
    queryKey: ['admin-tables', 'policy', tableId, 'audit'],
    queryFn: async () => {
      const [direct, legacy] = await Promise.all([
        client.activity(tableId, 'access_policy.'),
        client.activity(tableId, 'update_table'),
      ])
      return policyAuditRows(direct, legacy).slice(0, 5).map(policyAuditEntry)
    },
  })
  if (audit.isPending) return <StateView state="loading" message="Loading policy changes…" />
  if (audit.isError) return <LoadFailed what="the recent policy changes" query={audit} />
  if (audit.data.length === 0)
    return (
      <StateView
        state="empty"
        message="This instance doesn't keep earlier versions of a policy, and no recent policy change was found in the activity log."
      />
    )
  return (
    <>
      <Note tone="neutral">
        This instance doesn&apos;t keep earlier versions of a policy, so these recent changes from
        the activity log can&apos;t be compared or restored.
      </Note>
      <ActivityList
        search={{ bounded: 'The five newest policy changes from the activity log.' }}
        label="Recent policy changes"
        layout="table"
        columns={['Change', 'By', 'Saved']}
        items={audit.data.map((entry): ActivityItem => ({
          id: entry.id,
          tone: 'nothing-new',
          title: entry.summary,
          outcome: entry.who,
          when: entry.when ? momentText(entry.when, new Date(), { withDay: true }) : '',
        }))}
      />
    </>
  )
}
