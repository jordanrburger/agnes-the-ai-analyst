import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { IndexBody, relativeAgo, StateView, StatusMark, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { READINESS_ALL, READINESS_KEY } from './keys'
import { checkStatus, checkTitle } from './present'
import { CheckFix } from './ReadinessFix'
import { groupChecks, isDisclosureRow, readinessBanner, waitsForLender } from './readiness'
import type { WorkflowCheck, WorkflowShow } from './types'
import { useNow } from './useNow'
import { pluralize, pluralWord } from '../../patterns/pluralize'

function columnsFor(live: boolean, reduced: boolean): Column<WorkflowCheck>[] {
  const base: Column<WorkflowCheck>[] = [
    {
      id: 'check',
      header: 'Check',
      cell: (check) =>
        check.kind === 'probe' ? (
          <div className="tw:flex tw:flex-col">
            <span>{checkTitle(check)}</span>
            <span className="tw:text-sm tw:text-muted-foreground">
              {live ? 'Asked the connection' : 'Connection not asked'}
            </span>
          </div>
        ) : (
          checkTitle(check)
        ),
    },
    {
      id: 'status',
      header: 'Result',
      cell: (check) =>
        isDisclosureRow(check) ? 'Confirm when activating' : <StatusMark {...checkStatus(check)} />,
    },
  ]
  if (reduced) return base
  return [...base, { id: 'detail', header: 'Why', cell: (check) => <CheckFix check={check} /> }]
}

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
  const [showPassing, setShowPassing] = useState(false)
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
  const banner = report ? readinessBanner(report, checks, !reduced) : null
  const passing = checks.filter((check) => check.status === 'ok')
  const problems = groupChecks(checks.filter((check) => check.status !== 'ok'))
  const asked = live && Boolean(probed.data)
  const columns = columnsFor(asked, reduced)
  const rowKey = (check: WorkflowCheck) => `${check.code}:${check.subject ?? ''}:${check.path}`

  const recheck = () => {
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {report && banner && !pending && !error && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{banner.body}</p>
      )}
      <SectionCard
        id="workflow-readiness"
        title={
          report?.version_number ? `Readiness of version ${report.version_number}` : 'Readiness'
        }
        meta={report && checkedAt > 0 ? `Checked ${relativeAgo(checkedAt, now)}` : undefined}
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
        <div className="tw:flex tw:flex-col tw:gap-3">
          {(problems.length > 0 || pending || error || checks.length === 0) && (
            <IndexBody
              columns={columns}
              rows={report ? problems : undefined}
              rowKey={rowKey}
              state={
                pending ? 'loading' : error ? 'failed' : checks.length === 0 ? 'empty' : 'ready'
              }
              messages={{
                loading: 'Checking…',
                empty: 'This workflow has no saved version to check yet.',
                failed: error ? workflowError(error) : undefined,
              }}
            />
          )}
          {passing.length > 0 && !pending && !error && (
            <>
              <div className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
                <span>
                  {problems.length > 0
                    ? `${pluralize(passing.length, 'check')} ${pluralWord(passing.length, 'passes', 'pass')}`
                    : `All ${pluralize(passing.length, 'check')}`}
                </span>
                <span aria-hidden="true">·</span>
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  aria-expanded={showPassing}
                  onClick={() => setShowPassing((open) => !open)}
                >
                  {showPassing ? 'Hide' : 'Show'}
                </Button>
              </div>
              {showPassing && (
                <IndexBody
                  columns={columns}
                  rows={passing}
                  rowKey={rowKey}
                  state="ready"
                  messages={{ loading: '', empty: '' }}
                />
              )}
            </>
          )}
        </div>
      </SectionCard>
    </div>
  )
}
