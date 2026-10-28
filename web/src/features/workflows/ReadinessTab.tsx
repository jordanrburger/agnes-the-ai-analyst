import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { IndexBody, Note, relativeAgo, StateView, StatusMark, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { READINESS_KEY } from './keys'
import { checkStats, checkStatus, checkTitle, plural } from './present'
import type { WorkflowCheck, WorkflowShow } from './types'
import { useNow } from './useNow'

const ALL_COLUMNS: Column<WorkflowCheck>[] = [
  { id: 'check', header: 'Check', cell: (check) => checkTitle(check) },
  {
    id: 'status',
    header: 'Result',
    cell: (check) => <StatusMark {...checkStatus(check)} />,
  },
  { id: 'detail', header: 'Why', cell: (check) => check.message },
  {
    id: 'kind',
    header: 'How',
    cell: (check) => (check.kind === 'probe' ? 'Live' : 'In Agnes'),
  },
]

const REDUCED_COLUMNS = ALL_COLUMNS.filter((column) => column.id !== 'detail')

export function ReadinessTab({
  api,
  show,
  reduced = false,
}: {
  api: ApiClient
  show: WorkflowShow
  reduced?: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const version = reduced ? null : (show.version?.version_number ?? null)
  const now = useNow()
  const [live, setLive] = useState(false)
  const local = useQuery({
    queryKey: READINESS_KEY(id, false, version),
    queryFn: () => client.readiness(id, false, version),
    retry: false,
  })
  const probed = useQuery({
    queryKey: READINESS_KEY(id, true, version),
    queryFn: () => client.readiness(id, true, version),
    enabled: live,
    retry: false,
  })
  const report = live && probed.data ? probed.data : local.data
  const checking = local.isFetching || (live && probed.isFetching)
  const checkedAt = live && probed.data ? probed.dataUpdatedAt : local.dataUpdatedAt
  const pending = local.isPending || (live && probed.isFetching)
  const error =
    (live && probed.isError ? probed.error : null) ?? (local.isError ? local.error : null)

  if (local.isError && isForbidden(local.error)) {
    return (
      <StateView
        state="blocked"
        message="Only the owner and the owner’s deputies can see whether this workflow is ready."
      />
    )
  }

  const checks = report?.checks ?? []
  const stats = checkStats(checks)
  const ready = report?.ready === true

  const recheck = () => {
    void queryClient.invalidateQueries({ queryKey: READINESS_KEY(id, false, version) })
    if (live) void queryClient.invalidateQueries({ queryKey: READINESS_KEY(id, true, version) })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {report && !pending && (
        <Note
          tone={ready ? 'neutral' : 'danger'}
          heading={ready ? 'Ready to activate' : 'Not ready yet'}
        >
          {ready
            ? `Every check passed for version ${report.version_number}. Nothing here called a model.`
            : `${plural(stats.problems + stats.unknown, 'check')} did not pass for version ${report.version_number ?? 'the latest'}. Activating is blocked until they do.`}
        </Note>
      )}
      <SectionCard
        id="workflow-readiness"
        title={report?.version_number ? `Version ${report.version_number}` : 'Readiness'}
        meta={
          report
            ? `${plural(stats.ok, 'check')} passed${live && probed.data ? ', connections asked' : ''}${checkedAt > 0 ? ` · checked ${relativeAgo(checkedAt, now)}` : ''}`
            : undefined
        }
        actions={
          <>
            {!reduced && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={probed.isFetching}
                onClick={() => (live ? void probed.refetch() : setLive(true))}
              >
                {probed.isFetching ? 'Asking the connections…' : 'Check connections'}
              </Button>
            )}
            <Button
              type="button"
              variant="invisible"
              size="small"
              disabled={checking}
              onClick={recheck}
            >
              {checking ? 'Checking…' : 'Check again'}
            </Button>
          </>
        }
      >
        <IndexBody
          columns={reduced ? REDUCED_COLUMNS : ALL_COLUMNS}
          rows={report ? checks : undefined}
          rowKey={(check) => `${check.code}:${check.subject ?? ''}:${check.path}`}
          state={pending ? 'loading' : error ? 'failed' : checks.length === 0 ? 'empty' : 'ready'}
          messages={{
            loading: 'Checking…',
            empty: 'This workflow has no saved version to check yet.',
            failed: error ? workflowError(error) : undefined,
          }}
        />
      </SectionCard>
    </div>
  )
}
