import {
  Alert,
  Button,
  ButtonInline,
  ClipboardButton,
  FormGroup,
  Label,
  Textarea,
  Tooltip,
  TooltipProvider,
} from '@keboola/design'
import { Check, Pencil, ShieldOff, StickyNote, Undo2 } from '@keboola/design/icons'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  CodeBlock,
  ConfirmAction,
  DialogShell,
  FactList,
  IconButton,
  IndexBody,
  Note,
  StateView,
  Timestamp,
  type Column,
} from '../../patterns'
import { chatHref } from '../../patterns/PromptList'
import { toast } from '../../patterns/toast'
import { dataAppDetailApi } from './api'
import {
  durationWords,
  isApproved,
  isDeployed,
  shortSha,
  STATE_LABEL,
  summarizeDeployCheck,
  triggerWords,
  type DeployCheckReport,
} from './deploymentFormat'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { StatusMark } from '../../patterns/StatusMark'
import { DEPLOYMENT_DETAIL_QUERY_KEY, DEPLOYMENTS_QUERY_KEY, DETAIL_QUERY_KEY } from './keys'
import type { DataAppDeployment, DataAppDeploymentDetail, DataAppDetail } from './types'

const NOTE_MAX_LENGTH = 500
const NOTE_TOOLTIP_LABEL = 'Edit the note on this version'

const STATE_TONE: Record<string, StatusTone> = {
  succeeded: 'ready',
  failed: 'failed',
  deploying: 'running',
  superseded: 'stopped',
}

function approvalWord(d: DataAppDeployment): string {
  return isApproved(d) ? 'Approved' : 'Not approved'
}

function DeploymentNoteDialog({
  api,
  slug,
  deployment,
  onClose,
}: {
  api: ApiClient
  slug: string
  deployment: DataAppDeployment
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const current = deployment.note ?? ''
  const [text, setText] = useState(current)
  useEffect(() => setText(current), [current])

  const save = useMutation({
    mutationFn: (note: string) => client.setDeploymentNote(slug, deployment.id, note),
    onSuccess: (_data, note) => {
      toast(note ? 'Note saved' : 'Note removed', 'success')
      onClose()
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(slug) }),
        queryClient.invalidateQueries({
          queryKey: DEPLOYMENT_DETAIL_QUERY_KEY(slug, deployment.id),
        }),
      ])
    },
    meta: { errorShownInline: true },
  })
  const unchanged = text.trim() === current.trim()

  return (
    <DialogShell
      open
      title="Note on this version"
      body="Write down anything worth remembering about this version, for example that it should not be rolled back to."
      initialFocusId="deployment-note-text"
      error={save.isError ? humanError(save.error) : undefined}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {current && (
            <Button
              type="button"
              variant="secondary"
              disabled={save.isPending}
              onClick={() => save.mutate('')}
            >
              Clear note
            </Button>
          )}
          <Button
            type="button"
            variant={save.isPending || unchanged ? 'secondary' : 'primary'}
            disabled={save.isPending}
            disabledReason={unchanged ? 'Nothing to save yet.' : undefined}
            onClick={() => save.mutate(text.trim())}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="deployment-note-text">Note</Label>
        <Textarea
          id="deployment-note-text"
          value={text}
          onValueChange={setText}
          maxLength={NOTE_MAX_LENGTH}
          disabled={save.isPending}
        />
        <span className="tw:text-xs tw:text-muted-foreground">
          {text.length} / {NOTE_MAX_LENGTH}
        </span>
      </FormGroup>
    </DialogShell>
  )
}

function useDeploymentActions(api: ApiClient, app: DataAppDetail) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const refresh = (deploymentId: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({
        queryKey: DEPLOYMENT_DETAIL_QUERY_KEY(app.slug, deploymentId),
      }),
    ])

  const rollback = useMutation({
    meta: { errorShownInline: true },
    mutationFn: async (d: DataAppDeployment) => {
      let approving = !isApproved(d)
      if (approving)
        await client.approveDeployment(app.slug, d.id).catch((error: unknown) => {
          if (!(error instanceof ApiError && error.detail === 'approve_target_already_final'))
            throw error
          approving = false
        })
      try {
        return await client.rollback(app.slug, d.id)
      } catch (error) {
        if (!approving) throw error
        const revoked = await client.unapproveDeployment(app.slug, d.id).then(
          () => true,
          () => false,
        )
        if (revoked) throw error
        throw new Error(
          `${humanError(error)} The version is still approved. Revoke the approval in its details if it is not safe to go back to.`,
          { cause: error },
        )
      }
    },
    onSuccess: (_data, d) => {
      toast(`Rolling back to ${shortSha(d.sha)}`, 'success')
      return Promise.all([
        refresh(d.id),
        queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
      ])
    },
    onError: (_error, d) => refresh(d.id),
  })
  const approve = useMutation({
    mutationFn: (deploymentId: string) => client.approveDeployment(app.slug, deploymentId),
    onSuccess: (_data, deploymentId) => {
      toast('Approved for production', 'success')
      return refresh(deploymentId)
    },
    onError: (e: unknown) => toast.error(humanError(e)),
  })
  const unapprove = useMutation({
    mutationFn: (deploymentId: string) => client.unapproveDeployment(app.slug, deploymentId),
    onSuccess: (_data, deploymentId) => {
      toast('Approval revoked', 'success')
      return refresh(deploymentId)
    },
    onError: (e: unknown) => toast.error(humanError(e)),
  })
  return { rollback, approve, unapprove }
}

type DeploymentActions = ReturnType<typeof useDeploymentActions>

function latestAttempt(
  rows: DataAppDeployment[],
  deployedSha: string | null | undefined,
): DataAppDeployment | null {
  if (!deployedSha) return null
  return rows.find((d) => d.mode === 'prod' && d.sha === deployedSha) ?? null
}

export function liveDeploymentId(
  rows: DataAppDeployment[],
  deployedSha: string | null | undefined,
): string | null {
  const latest = latestAttempt(rows, deployedSha)
  return latest?.state === 'succeeded' ? latest.id : null
}

export function canRollBackTo(
  d: DataAppDeployment,
  app: Pick<DataAppDetail, 'is_draft' | 'deployed_sha' | 'repo_mode'>,
  rows: DataAppDeployment[],
): boolean {
  const latest = latestAttempt(rows, app.deployed_sha)
  const running = latest ? latest.state !== 'failed' : Boolean(app.deployed_sha)
  return (
    !app.is_draft &&
    app.repo_mode !== 'external' &&
    d.mode === 'prod' &&
    isDeployed(d) &&
    Boolean(d.sha) &&
    !(running && d.sha === app.deployed_sha)
  )
}

function RollBackButton({
  d,
  withText = false,
  onRollBack,
}: {
  d: DataAppDeployment
  withText?: boolean
  onRollBack: (d: DataAppDeployment) => void
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      size={withText ? undefined : 'small'}
      aria-label={`Roll back to ${shortSha(d.sha)}`}
      onClick={() => onRollBack(d)}
    >
      <Undo2 aria-hidden size={14} />
      Roll back
    </Button>
  )
}

function RollBackDialog({
  d,
  app,
  busy,
  error,
  alternative,
  onCancel,
  onConfirm,
  onSwitch,
}: {
  d: DataAppDeployment | null
  app: DataAppDetail
  busy: boolean
  error?: string
  alternative: DataAppDeployment | null
  onCancel: () => void
  onConfirm: (d: DataAppDeployment) => void
  onSwitch: (d: DataAppDeployment) => void
}) {
  const approved = d ? isApproved(d) : false
  const flagged = Boolean(d?.note) && !approved
  return (
    <ConfirmAction
      open={d !== null}
      title={d ? `Roll back to ${shortSha(d.sha)}?` : 'Roll back'}
      body={
        d ? (
          <>
            {`${app.name} redeploys this version`}
            {d.started_at ? (
              <>
                {' from '}
                <Timestamp value={d.started_at} />
              </>
            ) : null}
            {d.triggered_by ? `, deployed by ${d.triggered_by}` : ''}
            {'. Everyone who opens the app gets that version.'}
          </>
        ) : undefined
      }
      confirmLabel={
        approved ? 'Roll back' : flagged ? 'Approve and roll back anyway' : 'Approve and roll back'
      }
      busyLabel="Rolling back…"
      busy={busy}
      tone={flagged ? 'danger' : 'primary'}
      error={error}
      onCancel={onCancel}
      onConfirm={() => d && onConfirm(d)}
    >
      {d?.note && <Note tone="warn">{`Note on this version: ${d.note}`}</Note>}
      {d && !approved && (
        <Note tone="neutral">
          {"This version isn't approved yet. Rolling back approves it as safe to go back to."}
          {alternative && (
            <>
              {` ${shortSha(alternative.sha)} is already approved. `}
              <ButtonInline
                type="button"
                color="link"
                disabled={busy}
                onClick={() => onSwitch(alternative)}
              >
                {`Roll back to ${shortSha(alternative.sha)} instead`}
              </ButtonInline>
            </>
          )}
        </Note>
      )}
    </ConfirmAction>
  )
}

function VersionActions({
  d,
  actions,
  onApprove,
  onRevoke,
  withText = false,
}: {
  d: DataAppDeployment
  actions: DeploymentActions
  onApprove: (d: DataAppDeployment) => void
  onRevoke: (d: DataAppDeployment) => void
  withText?: boolean
}) {
  const deployed = isDeployed(d)
  const size = withText ? 'medium' : 'small'
  return (
    <>
      {deployed && !isApproved(d) && (
        <IconButton
          variant="secondary"
          size={size}
          disabled={actions.approve.isPending}
          label="Mark this version as safe to go back to"
          onClick={() => onApprove(d)}
        >
          <Check aria-hidden size={14} />
          {withText && 'Approve'}
        </IconButton>
      )}
      {deployed && isApproved(d) && (
        <IconButton
          variant="secondary"
          size={size}
          disabled={actions.unapprove.isPending}
          label="Stop marking this version as safe to go back to"
          onClick={() => onRevoke(d)}
        >
          <ShieldOff aria-hidden size={14} />
          {withText && 'Revoke approval'}
        </IconButton>
      )}
    </>
  )
}

function DeploymentDetailBody({
  detail,
  app,
  canChat,
  shaOf,
}: {
  detail: DataAppDeploymentDetail
  app: DataAppDetail
  canChat: boolean
  shaOf: (id: string) => string | undefined
}) {
  const check = summarizeDeployCheck(detail.deploy_check as DeployCheckReport)
  const log = detail.log_tail || ''
  const lineCount = log ? log.split('\n').length : 0
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <StatusMark
          tone={STATE_TONE[detail.state] ?? 'draft'}
          label={STATE_LABEL[detail.state] ?? sentenceWord(detail.state)}
        />
        <StatusMark tone={isApproved(detail) ? 'ready' : 'draft'} label={approvalWord(detail)} />
      </div>
      {detail.state === 'failed' && detail.error && <Alert variant="error">{detail.error}</Alert>}
      <FactList
        facts={[
          {
            label: 'Version',
            value: (
              <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
                <code>{shortSha(detail.sha)}</code>
                {detail.sha && (
                  <ClipboardButton
                    text={detail.sha}
                    tooltip="Copied"
                    variant="invisible"
                    size="small"
                  >
                    Copy full commit
                  </ClipboardButton>
                )}
              </span>
            ),
          },
          { label: 'Trigger', value: triggerWords(detail, shaOf) },
          { label: 'Started by', value: detail.triggered_by || '—' },
          { label: 'Started', value: <Timestamp value={detail.started_at} /> },
          { label: 'Finished', value: <Timestamp value={detail.finished_at} /> },
          { label: 'Took', value: durationWords(detail.started_at, detail.finished_at) },
          { label: 'Note', value: detail.note || 'No note' },
        ]}
      />
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p className="tw:m-0 tw:text-sm">{check.sentence}</p>
        {check.findings.length > 0 && (
          <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-1 tw:pl-5 tw:text-sm">
            {check.findings.map((f) => (
              <li key={f.key}>
                <strong>{f.ruleId}</strong> {f.message}
                {f.where && <code className="tw:ml-1">{f.where}</code>}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <strong className="tw:text-sm">Deploy log</strong>
          {lineCount > 0 && (
            <span className="tw:text-xs tw:text-muted-foreground">Last {lineCount} lines</span>
          )}
          {log && (
            <ClipboardButton text={log} tooltip="Copied" variant="secondary" size="small">
              Copy log
            </ClipboardButton>
          )}
          {log && canChat && (
            <Button asChild variant="secondary" size="small">
              <AppLink
                href={chatHref(
                  `Help me debug the deploy of my app "${app.name}" (slug ${app.slug}). This is the deploy log:\n\n${log.slice(-6000)}`,
                )}
              >
                Debug in chat
              </AppLink>
            </Button>
          )}
        </div>
        <CodeBlock code={log || '(empty)'} label="Deploy log" />
      </div>
    </div>
  )
}

function DeploymentDetailDialog({
  api,
  app,
  deploymentId,
  canChat,
  shaOf,
  actions,
  onApprove,
  onRevoke,
  onEditNote,
  canRollBack,
  onRollBack,
  onClose,
}: {
  api: ApiClient
  app: DataAppDetail
  deploymentId: string
  canChat: boolean
  shaOf: (id: string) => string | undefined
  actions: DeploymentActions
  onApprove: (d: DataAppDeployment) => void
  onRevoke: (d: DataAppDeployment) => void
  onEditNote: (d: DataAppDeployment) => void
  canRollBack: (d: DataAppDeployment) => boolean
  onRollBack: (d: DataAppDeployment) => void
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const detail = useQuery({
    queryKey: DEPLOYMENT_DETAIL_QUERY_KEY(app.slug, deploymentId),
    queryFn: () => client.deploymentDetail(app.slug, deploymentId),
  })
  const data = detail.data as DataAppDeploymentDetail | undefined

  return (
    <DialogShell
      open
      title="Deployment details"
      onDismiss={onClose}
      actions={
        <>
          {data && (
            <>
              <IconButton
                variant="secondary"
                label={data.note ? NOTE_TOOLTIP_LABEL : 'Add a note to this version'}
                onClick={() => onEditNote(data)}
              >
                {data.note ? 'Edit note' : 'Add note'}
              </IconButton>
              <VersionActions
                d={data}
                actions={actions}
                onApprove={onApprove}
                onRevoke={onRevoke}
                withText
              />
              {canRollBack(data) && <RollBackButton d={data} withText onRollBack={onRollBack} />}
            </>
          )}
          <Button type="button" variant="primary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      {detail.isPending ? (
        <StateView state="loading" message="Loading deployment…" />
      ) : detail.isError || !data ? (
        <StateView state="failed" message={humanError(detail.error)} />
      ) : (
        <DeploymentDetailBody detail={data} app={app} canChat={canChat} shaOf={shaOf} />
      )}
    </DialogShell>
  )
}

export function DeploymentsSection({
  api,
  app,
  canChat = false,
}: {
  api: ApiClient
  app: DataAppDetail
  canChat?: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const [detailId, setDetailId] = useState<string | null>(null)
  const [noteFor, setNoteFor] = useState<DataAppDeployment | null>(null)
  const [revoking, setRevoking] = useState<DataAppDeployment | null>(null)
  const [rollingBack, setRollingBack] = useState<DataAppDeployment | null>(null)
  const [approving, setApproving] = useState<DataAppDeployment | null>(null)
  const approveVersion = (d: DataAppDeployment) =>
    d.note ? setApproving(d) : actions.approve.mutate(d.id)
  const actions = useDeploymentActions(api, app)

  const list = useQuery({
    queryKey: DEPLOYMENTS_QUERY_KEY(app.slug),
    queryFn: () => client.deployments(app.slug),
  })
  const rows = list.data?.deployments ?? []
  const shaOf = (id: string) => rows.find((r) => r.id === id)?.sha
  const liveId = liveDeploymentId(rows, app.deployed_sha)
  const canRollBack = (d: DataAppDeployment) => canRollBackTo(d, app, rows)
  const startRollBack = (d: DataAppDeployment) => {
    actions.rollback.reset()
    setDetailId(null)
    setRollingBack(d)
  }

  const columns: Column<DataAppDeployment>[] = [
    {
      id: 'state',
      header: 'State',
      cell: (d) =>
        d.id === liveId
          ? `Live · ${approvalWord(d)}`
          : isDeployed(d)
            ? `${STATE_LABEL[d.state] ?? d.state} · ${approvalWord(d)}`
            : (STATE_LABEL[d.state] ?? d.state),
    },
    {
      id: 'commit',
      header: 'Commit',
      cell: (d) => (
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
          <code>{(d.sha || '—').slice(0, 12)}</code>
          {d.note && (
            <TooltipProvider>
              <Tooltip tooltip={d.note} placement="top">
                <span
                  tabIndex={0}
                  className="tw:text-xs tw:text-muted-foreground"
                  style={{
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                    overflowWrap: 'anywhere',
                  }}
                >
                  {d.note}
                </span>
              </Tooltip>
            </TooltipProvider>
          )}
        </div>
      ),
    },
    { id: 'trigger', header: 'Trigger', cell: (d) => triggerWords(d, shaOf) },
    { id: 'started', header: 'Started', cell: (d) => <Timestamp value={d.started_at} /> },
    {
      id: 'actions',
      header: '',
      cell: (d) => (
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <IconButton
            variant="secondary"
            size="small"
            label="Show details and the deploy log"
            onClick={() => setDetailId(d.id)}
          >
            Details
          </IconButton>
          <IconButton
            variant="secondary"
            size="small"
            label={d.note ? NOTE_TOOLTIP_LABEL : 'Add a note to this version'}
            onClick={() => setNoteFor(d)}
          >
            {d.note ? <Pencil aria-hidden size={14} /> : <StickyNote aria-hidden size={14} />}
          </IconButton>
          {canRollBack(d) && <RollBackButton d={d} onRollBack={startRollBack} />}
        </div>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {app.is_draft
          ? 'Newest first. A draft records no commit, so there is nothing to roll back to.'
          : 'Newest first. Roll back to any earlier version that deployed. Approve a version in its details to mark it as safe to go back to, and add a note to warn people off one.'}
      </p>
      <IndexBody
        columns={columns}
        rows={rows}
        rowKey={(d) => d.id}
        state={list.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No deployments yet.' }}
        view="table"
      />
      {detailId && (
        <DeploymentDetailDialog
          api={api}
          app={app}
          deploymentId={detailId}
          canChat={canChat}
          shaOf={shaOf}
          actions={actions}
          onApprove={approveVersion}
          onRevoke={setRevoking}
          onEditNote={setNoteFor}
          canRollBack={canRollBack}
          onRollBack={startRollBack}
          onClose={() => setDetailId(null)}
        />
      )}
      {noteFor && (
        <DeploymentNoteDialog
          api={api}
          slug={app.slug}
          deployment={noteFor}
          onClose={() => setNoteFor(null)}
        />
      )}
      <RollBackDialog
        d={rollingBack}
        app={app}
        alternative={
          rows.find((r) => r.id !== rollingBack?.id && isApproved(r) && canRollBack(r)) ?? null
        }
        onSwitch={(alt) => {
          actions.rollback.reset()
          setRollingBack(alt)
        }}
        busy={actions.rollback.isPending}
        error={actions.rollback.isError ? humanError(actions.rollback.error) : undefined}
        onCancel={() => {
          if (!actions.rollback.isPending) setRollingBack(null)
        }}
        onConfirm={(d) => actions.rollback.mutate(d, { onSuccess: () => setRollingBack(null) })}
      />
      <ConfirmAction
        open={approving !== null}
        title={approving ? `Approve ${shortSha(approving.sha)}?` : 'Approve'}
        body="Approving marks this version as safe to go back to, so anyone can roll back to it in one step."
        confirmLabel="Approve anyway"
        busyLabel="Approving…"
        busy={actions.approve.isPending}
        onCancel={() => setApproving(null)}
        onConfirm={() => {
          if (approving) actions.approve.mutate(approving.id)
          setApproving(null)
        }}
      >
        {approving?.note && <Note tone="warn">{`Note on this version: ${approving.note}`}</Note>}
      </ConfirmAction>
      <ConfirmAction
        open={revoking !== null}
        title="Revoke approval?"
        body="It stops being marked as safe to go back to. Rolling back to it later asks to approve it again."
        confirmLabel="Revoke approval"
        busyLabel="Revoking…"
        busy={actions.unapprove.isPending}
        tone="primary"
        onCancel={() => setRevoking(null)}
        onConfirm={() => {
          if (revoking) actions.unapprove.mutate(revoking.id)
          setRevoking(null)
        }}
      />
    </div>
  )
}
