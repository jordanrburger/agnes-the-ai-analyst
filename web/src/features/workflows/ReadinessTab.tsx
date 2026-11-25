import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { IndexBody, Note, relativeAgo, StateView, StatusMark, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { READINESS_ALL, READINESS_KEY } from './keys'
import { checkStats, checkStatus, checkTitle } from './present'
import { CheckFix } from './ReadinessFix'
import { isDisclosureRow, readinessBanner, waitsForLender } from './readiness'
import type { WorkflowCheck, WorkflowShow } from './types'
import { useNow } from './useNow'
import { pluralize } from '../../patterns/pluralize'

const ALL_COLUMNS: Column<WorkflowCheck>[] = [
  { id: 'check', header: 'Check', cell: (check) => checkTitle(check) },
  {
    id: 'status',
    header: 'Result',
    cell: (check) =>
      isDisclosureRow(check) ? 'Confirm when activating' : <StatusMark {...checkStatus(check)} />,
  },
  { id: 'detail', header: 'Why', cell: (check) => <CheckFix check={check} /> },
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
  versionOverride = null,
  isOwner = false,
}: {
  api: ApiClient
  show: WorkflowShow
  reduced?: boolean
  versionOverride?: number | null
  isOwner?: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const version = reduced ? null : (versionOverride ?? show.version?.version_number ?? null)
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
  const askLenders = useMutation({
    mutationFn: () => client.askLenders(id, report?.version_number ?? version),
    onSuccess: (result) =>
      toast.success(
        result.asked > 0
          ? `Asked ${pluralize(result.asked, 'person', 'people')} to lend what this version needs.`
          : 'Nobody to ask: this version waits for no consent or lent agent.',
      ),
    onError: (failure: unknown) => toast.error(workflowError(failure)),
  })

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
  const banner = report ? readinessBanner(report) : null

  const recheck = () => {
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {report && banner && !pending && !error && (
        <Note tone={banner.tone} heading={banner.heading}>
          {banner.body}
        </Note>
      )}
      <SectionCard
        id="workflow-readiness"
        title={report?.version_number ? `Version ${report.version_number}` : 'Readiness'}
        meta={
          report
            ? `${pluralize(stats.ok, 'check')} passed${live && probed.data ? ', connections asked' : ''}${checkedAt > 0 ? ` · checked ${relativeAgo(checkedAt, now)}` : ''}`
            : undefined
        }
        actions={
          <>
            {isOwner && !reduced && checks.some(waitsForLender) && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={askLenders.isPending}
                onClick={() => askLenders.mutate()}
              >
                {askLenders.isPending ? 'Asking…' : 'Ask lenders'}
              </Button>
            )}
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
