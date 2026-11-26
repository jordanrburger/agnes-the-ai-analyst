import { Button, ButtonInline, FormGroup, Label, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  ConfirmAction,
  DialogShell,
  FactList,
  ListRow,
  Note,
  SidePanelSection,
  StateView,
  StatusMark,
  Timestamp,
  type StatusTone,
} from '../../patterns'
import type { PersonOption } from '../../patterns/PersonPicker'
import { AdminPersonPicker } from '../artifact-handover/AdminPersonPicker'
import type { AdminDataSourcesClient } from './api'
import { DOCUMENT_SOURCES, isEntraGuid, type DocumentSourceType } from './documentSources'
import type { DocumentReaderStatus } from './types'

const STATES: Record<
  DocumentReaderStatus['status'],
  { tone: StatusTone; label: string; detail: string }
> = {
  unconfigured: {
    tone: 'draft',
    label: 'No credential',
    detail: 'Add a credential for this reader.',
  },
  awaiting_refresh: {
    tone: 'waiting',
    label: 'Not verified',
    detail: 'Run a refresh to verify access at the source.',
  },
  refreshing: {
    tone: 'running',
    label: 'Verifying',
    detail: 'Checking this reader’s access at the source.',
  },
  ready: { tone: 'ready', label: 'Verified', detail: 'The source verified this reader’s access.' },
  expired: {
    tone: 'unavailable',
    label: 'Expired',
    detail: 'The last access check has expired. Refresh to verify access again.',
  },
}

const INACTIVE_READER = {
  tone: 'unavailable' as const,
  label: 'Deactivated',
  detail: 'This person is deactivated in Agnes. You can remove their saved credential.',
}

type ReaderPerson = PersonOption & { active?: boolean }

const READER_ERRORS: Record<string, string> = {
  document_source_requires_dedicated_empty_collection:
    'This collection is in use. Choose an empty collection in a new source draft.',
  document_reader_credential_needs_renewal:
    'The source settings have changed. Replace this reader’s credential, then refresh access.',
  document_reader_refresh_in_progress: 'A refresh is running. Wait for it to finish and try again.',
  document_reader_scope_unavailable:
    'This SharePoint folder is no longer available for reader access. Check the source settings.',
  active_document_reader_not_found: 'This person is no longer active. Select another team member.',
  vault_unavailable:
    'The credential vault is unavailable. Check the vault configuration and try again.',
}

const INPUTS = {
  google_drive_documents: {
    subject: 'Google Drive permission ID',
    hint: 'Use the permissionId from Drive’s account information for this reader.',
    fields: [
      ['refresh_token', 'Refresh token'],
      ['client_secret', 'OAuth client secret'],
    ],
  },
  confluence: {
    subject: 'Atlassian account ID',
    hint: 'Use the account ID in this reader’s Atlassian profile URL or current-user response.',
    fields: [
      ['email', 'Atlassian account email'],
      ['api_token', 'API token'],
    ],
  },
  domino: {
    subject: 'Domino identity (sub)',
    hint: 'Use the sub value returned by Domino REST userinfo for this reader.',
    fields: [['access_token', 'Delegated access token']],
  },
  sharepoint_documents: {
    subject: 'Microsoft Entra object ID',
    hint: 'Use the Object ID from the Microsoft Entra user profile.',
    fields: [
      ['refresh_token', 'Delegated refresh token'],
      ['client_secret', 'Entra application client secret'],
    ],
  },
} as const

type EditorProps = {
  kind: DocumentSourceType
  connectionId: string
  client: AdminDataSourcesClient
  person: ReaderPerson
}
function ReaderEditor({ kind, connectionId, client, person }: EditorProps) {
  const queryClient = useQueryClient()
  const [jobId, setJobId] = useState<string | null>(null)
  const job = useQuery({
    queryKey: ['document-reader-job', connectionId, person.id, jobId],
    queryFn: () => client.documentReaderJob(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'queued' || status === 'running' ? 4000 : false
    },
    retry: false,
  })
  const refreshing = Boolean(
    jobId && (job.isPending || ['queued', 'running'].includes(job.data?.status ?? '')),
  )

  const reader = useQuery({
    queryKey: ['document-reader', connectionId, person.id],
    queryFn: () => client.documentReader(connectionId, person.id),
    refetchInterval: (query) => {
      const state = query.state.data
      if (state?.status === 'refreshing') return 5000
      if (state?.status === 'ready' && state.verified_until) {
        const remaining = Date.parse(state.verified_until) - Date.now()
        return Number.isFinite(remaining) && remaining >= 0
          ? Math.max(1000, Math.min(remaining + 100, 60000))
          : 5000
      }
      return false
    },
    retry: false,
  })
  const { refetch: reloadReader } = reader
  useEffect(() => {
    if (job.data?.status === 'done' || job.data?.status === 'failed') {
      void reloadReader()
      void queryClient.invalidateQueries({ queryKey: ['document-reader-roster', connectionId] })
    }
  }, [job.data?.status, reloadReader, queryClient, connectionId])
  const [dialog, setDialog] = useState<'write' | 'remove' | null>(null)
  const [busy, setBusy] = useState(false)
  const [subject, setSubject] = useState('')
  const [credential, setCredential] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [identityError, setIdentityError] = useState('')
  const [attempted, setAttempted] = useState(false)
  const fields = INPUTS[kind]
  const subjectError =
    kind === 'sharepoint_documents' && !isEntraGuid(subject)
      ? 'Enter the reader’s Microsoft Entra object ID as a GUID.'
      : !subject.trim()
        ? 'Enter this reader’s provider identity.'
        : ''
  const displayedSubjectError = attempted ? subjectError || identityError : ''
  const close = () => {
    setDialog(null)
    setError('')
    setIdentityError('')
    setSubject('')
    setCredential({})
    setAttempted(false)
  }
  const act = async (action: 'write' | 'remove' | 'refresh') => {
    if (action === 'write') {
      setAttempted(true)
      if (subjectError || fields.fields.some(([key]) => !credential[key]?.trim())) return
    }
    setError('')
    setIdentityError('')
    setBusy(true)
    setJobId(null)
    try {
      if (action === 'write')
        await client.saveDocumentReader(connectionId, person.id, subject.trim(), credential)
      else if (action === 'remove') await client.removeDocumentReader(connectionId, person.id)
      else {
        const result = await client.refreshDocumentReader(connectionId, person.id)
        setJobId(result.job_id)
      }
      close()
      await Promise.all([
        reader.refetch(),
        queryClient.invalidateQueries({ queryKey: ['document-reader-roster', connectionId] }),
      ])
    } catch (failure) {
      const detail = failure instanceof ApiError ? failure.detail : undefined
      if (action === 'write' && detail === 'document_reader_identity_mismatch') {
        setIdentityError(
          'Check the object ID and have this reader sign in to Agnes with the matching Microsoft Entra account, then try again.',
        )
        return
      }
      setError(
        (typeof detail === 'string' ? READER_ERRORS[detail] : null) ??
          (action === 'refresh'
            ? 'Could not queue the refresh. Check the saved credential and try again.'
            : action === 'remove'
              ? 'Could not remove access. Try again.'
              : 'Could not save the credential. Check the reader identity and the fields, then try again.'),
      )
    } finally {
      setBusy(false)
    }
  }
  if (reader.isPending) return <StateView state="loading" message="Loading reader access…" />
  if (reader.isError || !reader.data)
    return (
      <StateView
        state="failed"
        message="Could not load this reader’s access."
        action={<ButtonInline onClick={() => void reader.refetch()}>Try again</ButtonInline>}
      />
    )
  const row = reader.data
  const state = person.active === false ? INACTIVE_READER : STATES[row.status]
  if (!state)
    return (
      <StateView
        state="failed"
        message="This access status is unavailable."
        action={<ButtonInline onClick={() => void reader.refetch()}>Try again</ButtonInline>}
      />
    )
  const inactiveReason =
    person.active === false ? 'This reader is deactivated in Agnes.' : undefined
  return (
    <>
      <FactList
        label="Reader access"
        layout="properties"
        facts={[
          { label: 'Access', value: <StatusMark tone={state.tone} label={state.label} /> },
          ...(person.active !== false && row.verified_until
            ? [{ label: 'Verified until', value: <Timestamp value={row.verified_until} /> }]
            : []),
        ]}
      />
      <p role="status">{state.detail}</p>
      {refreshing && row.status !== 'refreshing' && (
        <Note tone="neutral" role="status">
          Refresh queued. Checking progress…
        </Note>
      )}
      {jobId && job.isError && (
        <Note tone="warn" action={{ label: 'Check progress', onClick: () => void job.refetch() }}>
          Could not load the refresh status.
        </Note>
      )}
      {job.data?.status === 'failed' && (
        <Note tone="danger">
          The refresh failed. Check this reader’s source identity, access and credential, then
          refresh again.
        </Note>
      )}
      {error && !dialog && <Note tone="danger">{error}</Note>}
      <Button
        type="button"
        variant={row.has_credential ? 'secondary' : 'primary'}
        disabled={busy}
        disabledReason={inactiveReason}
        onClick={() => {
          setError('')
          setDialog('write')
        }}
      >
        {row.has_credential ? 'Replace credential' : 'Add reader credential'}
      </Button>
      {row.has_credential && (
        <>
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            disabledReason={
              inactiveReason ??
              (refreshing || row.status === 'refreshing' ? STATES.refreshing.detail : undefined)
            }
            onClick={() => void act('refresh')}
          >
            Refresh access
          </Button>
          <ButtonInline
            disabled={busy}
            onClick={() => {
              setError('')
              setDialog('remove')
            }}
          >
            Remove reader access
          </ButtonInline>
        </>
      )}
      {dialog === 'write' && (
        <DialogShell
          open
          title={row.has_credential ? 'Replace reader credential' : 'Add reader credential'}
          onDismiss={() => {
            if (!busy) close()
          }}
          initialFocusId="doc-reader-subject"
          error={error || undefined}
          actions={
            <>
              <Button type="button" variant="invisible" disabled={busy} onClick={close}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={busy}
                onClick={() => void act('write')}
              >
                {busy ? 'Saving…' : 'Save credential'}
              </Button>
            </>
          }
        >
          {kind === 'sharepoint_documents' ? (
            <p>
              Have {person.name || person.email} grant delegated access to the Entra app configured
              for this source. Use the refresh token from your organization’s credential
              provisioning process and the Entra user object ID linked to this reader’s Agnes
              account.
            </p>
          ) : (
            <p>
              Use the {DOCUMENT_SOURCES[kind].name} identity belonging to{' '}
              {person.name || person.email}. Each reader uses their own credential.
            </p>
          )}
          {row.status === 'ready' && (
            <Note tone="warn">
              Replacing this credential hides this source’s documents from this reader until a new
              refresh succeeds.
            </Note>
          )}
          <FormGroup state={displayedSubjectError ? 'error' : 'default'}>
            <Label htmlFor="doc-reader-subject">{fields.subject}</Label>
            <TextInput
              id="doc-reader-subject"
              autoComplete="off"
              spellCheck={false}
              value={subject}
              aria-invalid={!!displayedSubjectError}
              aria-describedby={
                displayedSubjectError
                  ? 'doc-reader-subject-help doc-reader-subject-error'
                  : 'doc-reader-subject-help'
              }
              onValueChange={(value) => {
                setIdentityError('')
                setSubject(value)
              }}
            />
            <FormGroup.Help id="doc-reader-subject-help">{fields.hint}</FormGroup.Help>
            {displayedSubjectError && (
              <FormGroup.Error id="doc-reader-subject-error">
                {displayedSubjectError}
              </FormGroup.Error>
            )}
          </FormGroup>
          {fields.fields.map(([key, label]) => (
            <FormGroup
              key={key}
              state={attempted && !credential[key]?.trim() ? 'error' : 'default'}
            >
              <Label htmlFor={'doc-reader-' + key}>{label}</Label>
              <TextInput
                id={'doc-reader-' + key}
                type={key === 'email' ? 'email' : 'password'}
                autoComplete="off"
                spellCheck={false}
                value={credential[key] ?? ''}
                onValueChange={(value) => setCredential({ ...credential, [key]: value })}
              />
              {attempted && !credential[key]?.trim() && (
                <FormGroup.Error>
                  {kind === 'sharepoint_documents' && key === 'client_secret'
                    ? 'Enter the Entra application client secret.'
                    : `Enter the ${label.toLowerCase()}.`}
                </FormGroup.Error>
              )}
            </FormGroup>
          ))}
        </DialogShell>
      )}
      <ConfirmAction
        open={dialog === 'remove'}
        title="Remove this reader’s access?"
        body={`${person.name || person.email} will lose access to this source’s documents in Agnes. This also removes their saved credential.`}
        confirmLabel="Remove access"
        busy={busy}
        onCancel={close}
        onConfirm={() => void act('remove')}
        error={error || undefined}
      />
    </>
  )
}

export function DocumentReaderAccess({
  kind,
  connectionId,
  client,
  api,
}: Omit<EditorProps, 'person'> & { api: ApiClient }) {
  const [person, setPerson] = useState<ReaderPerson | null>(null)
  const [pages, setPages] = useState([''])
  const cursor = pages[pages.length - 1] ?? ''
  const roster = useQuery({
    queryKey: ['document-reader-roster', connectionId, cursor],
    queryFn: () => client.documentReaderRoster(connectionId, cursor),
    refetchInterval: 15000,
    retry: false,
  })
  const next = roster.data?.next_cursor
  const selected = roster.data?.items.find((item) => item.id === person?.id) ?? person
  return (
    <SidePanelSection title="Reader access">
      {roster.isPending ? (
        <StateView state="loading" message="Loading configured readers…" />
      ) : roster.isError ? (
        <StateView
          state="failed"
          message="Could not load configured readers."
          action={<ButtonInline onClick={() => void roster.refetch()}>Try again</ButtonInline>}
        />
      ) : roster.data.items.length ? (
        <div role="group" aria-label="Configured readers">
          {roster.data.items.map((item) => {
            const state = item.active ? STATES[item.status] : INACTIVE_READER
            return (
              <ListRow
                key={item.id}
                title={item.name || item.email}
                sub={item.name ? item.email : undefined}
                trailing={
                  state.tone === 'ready' ? (
                    state.label
                  ) : (
                    <StatusMark quiet tone={state.tone} label={state.label} />
                  )
                }
                selected={selected?.id === item.id}
                onClick={() => setPerson(item)}
              />
            )
          })}
        </div>
      ) : (
        <p>{cursor ? 'No readers remain on this page.' : 'No readers have a saved credential.'}</p>
      )}
      {pages.length > 1 && (
        <ButtonInline onClick={() => setPages((old) => old.slice(0, -1))}>
          Previous readers
        </ButtonInline>
      )}
      {next && (
        <ButtonInline onClick={() => setPages((old) => [...old, next])}>Next readers</ButtonInline>
      )}
      <FormGroup>
        <Label htmlFor="document-reader-picker">Team member</Label>
        <AdminPersonPicker
          id="document-reader-picker"
          label="Team member"
          api={api}
          value={selected}
          onChange={setPerson}
          blockInactive
          placeholder="Find a person by name or email"
        />
      </FormGroup>
      {selected && (
        <ReaderEditor
          key={selected.id}
          kind={kind}
          connectionId={connectionId}
          client={client}
          person={selected}
        />
      )}
    </SidePanelSection>
  )
}
