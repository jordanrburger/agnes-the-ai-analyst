import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  FactList,
  Note,
  StateView,
  Timestamp,
  type DetailPageProps,
  type DetailSection,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  RUNNING,
  TERMINAL,
  approvalOf,
  inputsOf,
  reportActionApi,
  reportActionKeys,
  type ActionEntity,
  type ActionRun,
  type ApprovalAnswer,
  type PolicyTool,
} from './api'

const STATUS_TEXT: Record<string, string> = {
  prepared: 'Waiting for your confirmation',
  running: 'Running',
  succeeded: 'Finished',
  failed: 'Did not run',
  unknown: 'Outcome not confirmed',
  cancelled: 'Cancelled',
  expired: 'Preview expired',
}

const OUTCOME_TEXT: Record<string, string> = {
  succeeded: 'The agent made its one change.',
  failed: 'The action stopped before it made a change.',
  unknown:
    'Agnes could not confirm whether the change was made. Check the other system before you run this again.',
  cancelled: 'The action was cancelled.',
  expired: 'This preview expired before it was confirmed. Prepare the action again.',
}

const PRE = 'tw:whitespace-pre-wrap tw:break-words tw:m-0'

function when(value: string | null | undefined) {
  return <Timestamp value={value ?? null} empty="not recorded" />
}

function show(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function rule(constraint: PolicyTool['constraints'][number]): string {
  const values = constraint.values.map(show).join(', ')
  return constraint.kind === 'fixed'
    ? `${constraint.argument} is always ${values}`
    : `${constraint.argument} may be one of ${values}`
}

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Something went wrong. Try again.'
}

function ToolList({ tools }: { tools: PolicyTool[] }) {
  if (tools.length === 0) return <p className="tw:m-0">No tools are listed for this agent.</p>
  return (
    <ul className="tw:m-0 tw:pl-4">
      {tools.map((tool) => (
        <li key={tool.tool_id}>
          <strong>{tool.source ? `${tool.source}: ${tool.tool}` : tool.tool}</strong>
          {tool.constraints.length > 0 ? (
            <ul className="tw:pl-4">
              {tool.constraints.map((constraint) => (
                <li key={constraint.argument}>{rule(constraint)}</li>
              ))}
            </ul>
          ) : (
            <span> — any arguments the agent chooses, shown to you before anything is changed</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function ApprovalCard({
  run,
  api,
  artifactId,
}: {
  run: ActionRun
  api: ApiClient
  artifactId: string
}) {
  const approval = approvalOf(run)
  const queryClient = useQueryClient()
  const [answer, setAnswer] = useState<ApprovalAnswer | null>(null)
  const decide = useMutation({
    mutationFn: (decision: 'allow' | 'deny') =>
      reportActionApi(api).answer(artifactId, run.id, approval?.approval_id ?? '', decision),
    onSuccess: (out) => {
      setAnswer(out)
      void queryClient.invalidateQueries({ queryKey: reportActionKeys.run(artifactId, run.id) })
    },
    onError: (error) => toast.error(errorText(error)),
  })

  if (answer && (!approval || approval.approval_id === answer.approval_id)) {
    return (
      <Note tone="neutral" heading="Your decision">
        <p className="tw:m-0">
          You chose {answer.decision === 'allow' ? 'Allow' : 'Deny'}.{' '}
          {answer.delivered
            ? 'Decision delivered to the agent.'
            : 'The decision was not delivered.'}{' '}
          {answer.resolved
            ? 'The agent has acted on it.'
            : 'Waiting for the agent to act on it; this page updates by itself.'}
        </p>
      </Note>
    )
  }
  if (!approval) return null
  return (
    <Note tone="warn" heading="The agent wants to make this change">
      <p className="tw:m-0">
        Source <strong>{approval.source ?? 'unknown'}</strong>, tool{' '}
        <strong>{approval.tool ?? 'unknown'}</strong>. Nothing is changed unless you allow it, and
        only this one change can be made.
      </p>
      <dl className="tw:my-2">
        {Object.entries(approval.arguments ?? {}).map(([name, value]) => (
          <div key={name}>
            <dt>
              <strong>{name}</strong>
            </dt>
            <dd className="tw:m-0">
              <pre className={PRE}>{show(value)}</pre>
            </dd>
          </div>
        ))}
      </dl>
      <p className="tw:m-0">Expires {when(approval.expires_at)}.</p>
      <div className="tw:flex tw:gap-2 tw:mt-2">
        <Button type="button" disabled={decide.isPending} onClick={() => decide.mutate('allow')}>
          Allow
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={decide.isPending}
          onClick={() => decide.mutate('deny')}
        >
          Deny
        </Button>
      </div>
    </Note>
  )
}

function Outcome({ run }: { run: ActionRun }) {
  const link = run.external_link
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0">{OUTCOME_TEXT[run.status] ?? STATUS_TEXT[run.status] ?? run.status}</p>
      {run.error_code ? <p className="tw:m-0">Reason: {run.error_code}</p> : null}
      {link ? (
        <div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => window.open(link, '_blank', 'noopener,noreferrer')}
          >
            Open the result
          </Button>
          <p className="tw:m-0 tw:mt-1">{link}</p>
        </div>
      ) : null}
    </div>
  )
}

export function useReportActionPage({
  api,
  artifactId,
  actionId,
  runParam,
  results,
}: {
  api: ApiClient
  artifactId: string
  actionId: string
  runParam?: string
  results: Record<string, string>
}): DetailPageProps<ActionEntity> {
  const client = reportActionApi(api)
  const queryClient = useQueryClient()
  const [runId, setRunId] = useState<string | undefined>(runParam)
  const actions = useQuery({
    queryKey: reportActionKeys.actions(artifactId),
    queryFn: async (): Promise<ActionEntity> => {
      const list = await client.actions(artifactId)
      const action = list.actions.find((a) => a.id === actionId)
      if (!action || list.version == null) throw new ApiError('No such action', 404)
      return { artifactId, version: list.version, action }
    },
  })
  const runKey = reportActionKeys.run(artifactId, runId ?? '')
  const runQuery = useQuery({
    queryKey: runKey,
    queryFn: () => client.run(artifactId, runId ?? ''),
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (status === RUNNING) return 2000
      return status === 'unknown' ? 15000 : false
    },
  })
  const run = runQuery.data

  const prepare = useMutation({
    mutationFn: (entity: ActionEntity) =>
      client.prepare(artifactId, actionId, entity.version, results),
    onSuccess: (out) => {
      queryClient.setQueryData(reportActionKeys.run(artifactId, out.run.id), out.run)
      setRunId(out.run.id)
    },
    onError: (error) => {
      toast.error(errorText(error))
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: reportActionKeys.actions(artifactId) })
      }
    },
  })
  const confirm = useMutation({
    mutationFn: (target: ActionRun) =>
      client.confirm(artifactId, target.id, target.payload_hash ?? ''),
    onSuccess: (out) => {
      queryClient.setQueryData(reportActionKeys.run(artifactId, out.run.id), out.run)
    },
    onError: (error) => toast.error(errorText(error)),
  })

  const sections = (entity: ActionEntity): DetailSection[] => {
    const { action } = entity
    const out: DetailSection[] = [
      {
        id: 'agent',
        title: 'The agent and what it may do',
        body: !action.runnable ? (
          <p className="tw:m-0">
            You may not run the agent behind this action. Ask the report&apos;s author or an admin
            to share it with you.
          </p>
        ) : !action.template_current ? (
          <p className="tw:m-0">
            The agent changed after the report was published, so this action is paused until the
            author publishes the report again.
          </p>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p className="tw:m-0">
              Agent: <strong>{String(action.agent?.name ?? action.agent?.id ?? 'unknown')}</strong>.
              It may call only these tools:
            </p>
            <ToolList tools={action.tools ?? []} />
          </div>
        ),
      },
    ]
    const fresh = !run || run.status === 'expired' || (TERMINAL.includes(run.status) && !run.mine)
    if (fresh || !run) {
      out.push({
        id: 'prepare',
        title: 'Numbers it will use',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p className="tw:m-0">
              Prepare freezes the task and the numbers from the report as you see them now. Nothing
              runs until you confirm.
            </p>
            {run?.status === 'expired' ? <p className="tw:m-0">{OUTCOME_TEXT.expired}</p> : null}
            <div>
              <Button
                type="button"
                disabled={!action.runnable || !action.template_current || prepare.isPending}
                onClick={() => prepare.mutate(entity)}
              >
                Prepare
              </Button>
            </div>
          </div>
        ),
      })
      return out
    }
    if (run.payload_withheld) {
      out.push({
        id: 'task',
        title: 'Task',
        body: (
          <p className="tw:m-0">
            The task is not shown because the numbers behind it are not available to you right now.
          </p>
        ),
      })
    } else {
      out.push({
        id: 'task',
        title: 'Frozen task',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <pre className={PRE}>{run.task}</pre>
            {inputsOf(run).map((input) => (
              <FactList
                key={input.alias}
                facts={[
                  { label: 'Input', value: `${input.alias} (query ${input.query})` },
                  { label: 'Computed', value: when(input.computed_at) },
                  {
                    label: 'Rows',
                    value: input.truncated
                      ? `${input.shown_rows} of ${input.row_count} shown to the agent (truncated)`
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
                ]}
              />
            ))}
          </div>
        ),
      })
    }
    if (run.status === 'prepared') {
      out.push({
        id: 'confirm',
        title: 'Confirm',
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p className="tw:m-0">
              The agent will start with exactly this task. Preview valid until{' '}
              {when(run.prepared_expires_at)}.
            </p>
            <div className="tw:flex tw:gap-2">
              <Button
                type="button"
                disabled={confirm.isPending || run.payload_withheld === true}
                onClick={() => confirm.mutate(run)}
              >
                Confirm and run
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={prepare.isPending}
                onClick={() => prepare.mutate(entity)}
              >
                Prepare again
              </Button>
            </div>
          </div>
        ),
      })
    } else {
      out.push({
        id: 'run',
        title: STATUS_TEXT[run.status] ?? run.status,
        body: (
          <div className="tw:flex tw:flex-col tw:gap-2">
            {run.status === RUNNING ? (
              <>
                <p className="tw:m-0">
                  The agent is working. This page updates by itself; you can close it and Agnes
                  notifies you when the action ends.
                </p>
                {run.mine ? <ApprovalCard run={run} api={api} artifactId={artifactId} /> : null}
              </>
            ) : (
              <Outcome run={run} />
            )}
            {!run.mine ? (
              <p className="tw:m-0">This run was started by someone else with the same numbers.</p>
            ) : null}
          </div>
        ),
      })
    }
    return out
  }

  return {
    query: actions,
    header: (entity) => ({
      eyebrow: 'Report action',
      title: entity.action.label,
      subtitle: `Version ${entity.version} of the report`,
      back: { href: `/artifacts/${artifactId}`, label: 'Report' },
      status: run ? { label: STATUS_TEXT[run.status] ?? run.status } : undefined,
    }),
    notes: () =>
      runQuery.isError ? (
        <Note tone="danger">{errorText(runQuery.error)}</Note>
      ) : prepare.isError && prepare.error instanceof ApiError && prepare.error.status === 409 ? (
        <Note tone="warn">{prepare.error.message}</Note>
      ) : null,
    sections,
    loading: 'Loading action…',
    failed: <StateView state="failed" message="Failed to load this action." />,
    notFound: <StateView state="not_found" message="This report has no such action." />,
  }
}
