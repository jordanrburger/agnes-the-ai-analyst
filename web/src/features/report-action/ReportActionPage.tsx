import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  CodeBlock,
  FactList,
  LoadFailed,
  Note,
  StateView,
  Timestamp,
  type DetailPageProps,
  type DetailSection,
  type FailedQuery,
  type QueryLike,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { chatHref, inputsOf, reportActionApi, reportActionKeys, type ActionEntity } from './api'

function when(value: string | null | undefined) {
  return <Timestamp value={value ?? null} empty="not recorded" />
}

function errorText(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Something went wrong. Try again.'
  const detail = error.detail
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const { message, hint } = detail as { message?: unknown; hint?: unknown }
    if (typeof message === 'string' && message) {
      return typeof hint === 'string' && hint ? `${message} ${hint}` : message
    }
  }
  return error.message
}

export function useReportActionPage({
  api,
  artifactId,
  actionId,
  previewParam,
  runParam,
  reportVersion,
  results,
}: {
  api: ApiClient
  artifactId: string
  actionId: string
  previewParam?: string
  runParam?: string
  reportVersion?: number
  results: Record<string, string>
}): DetailPageProps<ActionEntity> {
  const client = reportActionApi(api)
  const queryClient = useQueryClient()
  const router = useRouter()
  const [previewId, setPreviewId] = useState<string | undefined>(previewParam)
  const [seenParam, setSeenParam] = useState<string | undefined>(previewParam)
  if (previewParam !== seenParam) {
    setSeenParam(previewParam)
    setPreviewId(previewParam)
  }

  const adopt = (id: string) => {
    setPreviewId(id)
    const params = new URLSearchParams(window.location.search)
    params.set('preview', id)
    router.history.replace(
      `${window.location.pathname}?${params.toString()}${window.location.hash}`,
    )
  }

  const list = useQuery({
    queryKey: reportActionKeys.actions(artifactId),
    queryFn: () => client.actions(artifactId),
  })
  const previewQuery = useQuery({
    queryKey: reportActionKeys.preview(artifactId, actionId, previewId ?? ''),
    queryFn: () => client.preview(artifactId, actionId, previewId ?? ''),
    enabled: Boolean(previewId),
    retry: false,
  })
  const preview = previewQuery.data
  const runQuery = useQuery({
    queryKey: reportActionKeys.run(artifactId, runParam ?? ''),
    queryFn: () => client.run(artifactId, runParam ?? ''),
    enabled: Boolean(runParam),
    retry: false,
  })
  const earlierRun = runQuery.data

  const declared = list.data?.actions.find((a) => a.id === actionId)
  const headVersion = list.data?.version ?? null
  const entity: ActionEntity | undefined =
    declared && headVersion != null
      ? { artifactId, version: headVersion, action: declared }
      : undefined
  const refetch = () => list.refetch()
  const query: QueryLike<ActionEntity> & FailedQuery = entity
    ? { refetch, data: entity, isPending: false, isError: false }
    : list.isPending
      ? { refetch, isPending: true, isError: false }
      : {
          refetch,
          isPending: false,
          isError: true,
          error: list.error ?? new ApiError('No such action', 404),
        }

  const stale = reportVersion != null && headVersion != null && reportVersion !== headVersion

  const prepare = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (target: ActionEntity) =>
      client.prepare(artifactId, actionId, reportVersion ?? target.version, results),
    onSuccess: (out) => {
      queryClient.setQueryData(reportActionKeys.preview(artifactId, actionId, out.id), out)
      adopt(out.id)
    },
    onError: (error) => {
      toast.error(errorText(error))
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: reportActionKeys.actions(artifactId) })
      }
    },
  })

  const prepareButton = (target: ActionEntity, label: string) => (
    <Button
      type="button"
      variant={preview ? 'secondary' : 'primary'}
      disabled={prepare.isPending}
      disabledReason={
        stale
          ? 'The report has a newer version. Reload it first.'
          : target.action.runnable
            ? undefined
            : 'This action cannot be run.'
      }
      onClick={() => prepare.mutate(target)}
    >
      {label}
    </Button>
  )

  const sections = (target: ActionEntity): DetailSection[] => {
    const { action } = target
    const out: DetailSection[] = [
      {
        id: 'agent',
        title: 'Who receives the task',
        body: !action.runnable ? (
          <p className="tw:m-0">
            You may not run the agent behind this action. Ask the report&apos;s author or an admin
            to share it with you.
          </p>
        ) : (
          <p className="tw:m-0">
            Agent: <strong>{String(action.agent?.name ?? action.agent?.id ?? 'unknown')}</strong>.
            It opens as an ordinary chat with this agent, with your usual permissions and approvals.
          </p>
        ),
      },
    ]
    if (earlierRun && earlierRun.action_id === actionId) {
      out.push({
        id: 'earlier-run',
        title: 'Earlier run',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <FactList
              facts={[
                { label: 'Status', value: earlierRun.status },
                ...(earlierRun.error_code
                  ? [{ label: 'Reason', value: earlierRun.error_code }]
                  : []),
                ...(earlierRun.external_link
                  ? [
                      {
                        label: 'Result',
                        value: (
                          <AppLink href={earlierRun.external_link} external>
                            {earlierRun.external_link}
                          </AppLink>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
            <p className="tw:m-0">
              This run started before report actions opened a chat. It cannot be continued.
            </p>
          </div>
        ),
      })
    }
    if (previewId && previewQuery.isPending) {
      out.push({
        id: 'loading',
        title: 'Numbers it will use',
        body: <StateView state="loading" message="Loading your prepared task…" />,
      })
      return out
    }
    if (!preview) {
      out.push({
        id: 'prepare',
        title: 'Numbers it will use',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p className="tw:m-0">
              Prepare freezes the report author&apos;s task together with the numbers from the
              report as you see them now. Nothing is sent: you read and edit the task in the chat
              before you send it.
            </p>
            {previewQuery.isError ? (
              <p className="tw:m-0">{errorText(previewQuery.error)} Prepare the action again.</p>
            ) : null}
            <div>{prepareButton(target, 'Prepare')}</div>
          </div>
        ),
      })
      return out
    }
    out.push({
      id: 'task',
      title: 'Task proposed by the report author',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <CodeBlock code={preview.task ?? ''} label="Task proposed by the report author" wrap />
          {inputsOf(preview).map((input) => (
            <FactList
              key={input.alias}
              facts={[
                { label: 'Input', value: `${input.alias} (query ${input.query})` },
                { label: 'Computed', value: when(input.computed_at) },
                {
                  label: 'Rows',
                  value: input.truncated
                    ? `${input.shown_rows} of ${input.row_count} included (truncated)`
                    : `${input.shown_rows} of ${input.row_count}`,
                  tone: input.truncated ? 'warn' : undefined,
                },
                {
                  label: 'Verification',
                  value: input.verification
                    ? `${input.verification.status}${input.verification.reason ? ` (${input.verification.reason.replace(/_/g, ' ')})` : ''}`
                    : 'not recorded',
                  tone:
                    input.verification?.status === 'verified' ||
                    input.verification?.status === 'verified_narrowed'
                      ? undefined
                      : 'warn',
                },
                ...(input.verification?.missing_columns
                  ? [
                      {
                        label: 'Input columns missing in every row',
                        value: Object.entries(input.verification.missing_columns)
                          .flatMap(([name, columns]) =>
                            columns.map((column) => `${name}.${column}`),
                          )
                          .join(', '),
                        tone: 'warn' as const,
                      },
                    ]
                  : []),
              ]}
            />
          ))}
        </div>
      ),
    })
    out.push({
      id: 'open',
      title: 'Next step',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0">
            The chat opens with this task in the message box. Nothing is sent until you press Send,
            and you can change it first. Preview valid until {when(preview.expires_at)}.
          </p>
          <div className="tw:flex tw:gap-2">
            <Button asChild>
              <AppLink href={chatHref(preview)}>Open in chat</AppLink>
            </Button>
            {prepareButton(target, 'Prepare again')}
          </div>
        </div>
      ),
    })
    return out
  }

  return {
    query,
    header: (target) => ({
      eyebrow: 'Report action',
      title: target.action.label,
      subtitle: `Version ${target.version} of the report`,
      back: { href: `/artifacts/${artifactId}`, label: 'Report' },
    }),
    notes: () => (
      <>
        {stale ? (
          <Note
            tone="warn"
            action={{ label: 'Open the latest report', href: `/artifacts/${artifactId}` }}
          >
            The report changed: this action was opened from version {reportVersion}, and the report
            is now at version {headVersion}. Open the latest report and use the action there.
          </Note>
        ) : null}
        {runParam && runQuery.isError ? (
          <Note
            tone="warn"
            action={{ label: 'Try again', onClick: () => void runQuery.refetch() }}
          >
            This earlier run can&apos;t be loaded.
          </Note>
        ) : null}
        {prepare.isError && prepare.error instanceof ApiError && prepare.error.status === 409 ? (
          <Note tone="warn">{errorText(prepare.error)}</Note>
        ) : null}
      </>
    ),
    sections,
    loading: 'Loading action…',
    failed: <LoadFailed what="this action" query={query} />,
    notFound: <StateView state="not_found" message="This report has no such action." />,
  }
}
