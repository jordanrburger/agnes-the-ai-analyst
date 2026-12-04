import { Button, Checkbox, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState, type ReactNode } from 'react'
import type { PlacedErrors } from '../../api/errorMessages'
import { ConfirmAction, CopyValue, Note, ResultDialog, Timestamp } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import type { ConnectorChanges, ConnectorWithToken, IssueConnector, NewConnector } from './api'
import { pausedReason } from './columns'

const MAX_TTL_DAYS = 365
const MAX_CAP = 10_000
const MIN_TIMEOUT = 1
const MAX_TIMEOUT = 120

const SHARES_PEOPLE_HELP =
  'Tell it the names and email addresses of the people in the team that holds each report, and the reporter’s email.'

function parseDomains(text: string): string[] {
  return text.split(/[\s,]+/).filter(Boolean)
}

function wholeNumber(text: string, min: number, max: number): number | null {
  const trimmed = text.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const value = Number(trimmed)
  return value >= min && value <= max ? value : null
}

function Field({
  id,
  label,
  error,
  help,
  children,
}: {
  id: string
  label: string
  error?: string
  help?: string
  children: ReactNode
}) {
  return (
    <FormGroup state={error ? 'error' : 'default'}>
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error ? (
        <FormGroup.Error role="alert">{error}</FormGroup.Error>
      ) : (
        help && <FormGroup.Help>{help}</FormGroup.Help>
      )}
    </FormGroup>
  )
}

function DomainsField({
  value,
  error,
  onChange,
}: {
  value: string
  error?: string
  onChange: (value: string) => void
}) {
  return (
    <Field
      id="icn-domains"
      label="Email domains"
      error={error}
      help="One per line. Posters with these domains are matched to their users; with none, everyone posts as an external reporter."
    >
      <Textarea
        id="icn-domains"
        state={error ? 'error' : 'default'}
        aria-invalid={error ? true : undefined}
        value={value}
        minRows={3}
        placeholder="example.com"
        onValueChange={onChange}
      />
    </Field>
  )
}

function ReachChoices({
  opensThreads,
  sharesPeople,
  onOpensThreads,
  onSharesPeople,
}: {
  opensThreads: boolean
  sharesPeople: boolean
  onOpensThreads: (on: boolean) => void
  onSharesPeople: (on: boolean) => void
}) {
  return (
    <>
      <Checkbox
        checked={opensThreads}
        description="The report form then says the report is also posted there."
        onCheckedChange={(on) => onOpensThreads(on === true)}
      >
        Open a thread for each report filed here
      </Checkbox>
      <Checkbox
        checked={sharesPeople}
        description={SHARES_PEOPLE_HELP}
        onCheckedChange={(on) => onSharesPeople(on === true)}
      >
        Share people with this Issue Connector
      </Checkbox>
    </>
  )
}

function LifetimeField({
  value,
  invalid,
  onChange,
}: {
  value: string
  invalid: boolean
  onChange: (value: string) => void
}) {
  return (
    <Field
      id="icn-lifetime"
      label="Token lifetime in days"
      error={invalid ? `Enter a whole number from 1 to ${MAX_TTL_DAYS}.` : undefined}
      help={`From 1 to ${MAX_TTL_DAYS}. Leave empty for the instance’s service account token lifetime (90 days unless changed).`}
    >
      <TextInput
        id="icn-lifetime"
        inputMode="numeric"
        autoComplete="off"
        value={value}
        onValueChange={onChange}
      />
    </Field>
  )
}

function lifetimeOf(text: string): { days: number | null; invalid: boolean } {
  if (text.trim() === '') return { days: null, invalid: false }
  const days = wholeNumber(text, 1, MAX_TTL_DAYS)
  return { days, invalid: days === null }
}

export function CreateConnectorDialog({
  open,
  busy,
  problems,
  onEdit,
  onCancel,
  onCreate,
}: {
  open: boolean
  busy: boolean
  problems: PlacedErrors
  onEdit: () => void
  onCancel: () => void
  onCreate: (body: NewConnector) => void
}) {
  const [name, setName] = useState('')
  const [domains, setDomains] = useState('')
  const [opensThreads, setOpensThreads] = useState(false)
  const [sharesPeople, setSharesPeople] = useState(false)
  const [lifetime, setLifetime] = useState('')
  useEffect(() => {
    if (open) {
      setName('')
      setDomains('')
      setOpensThreads(false)
      setSharesPeople(false)
      setLifetime('')
    }
  }, [open])
  const ttl = lifetimeOf(lifetime)
  const edited = (apply: () => void) => {
    onEdit()
    apply()
  }
  const reason = !name.trim()
    ? 'Name it first.'
    : ttl.invalid
      ? 'Fix the token lifetime.'
      : undefined
  return (
    <DialogShell
      open={open}
      title="New Issue Connector"
      body="Its token is shown once, after you create it. Give it to whoever runs this Issue Connector."
      initialFocusId="icn-name"
      error={problems.rest}
      dirty={name.trim() !== '' || domains.trim() !== '' || lifetime.trim() !== ''}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={busy}
            disabledReason={reason}
            onClick={() =>
              onCreate({
                name: name.trim(),
                match_email_domains: parseDomains(domains),
                opens_threads: opensThreads,
                shares_people: sharesPeople,
                token_expires_in_days: ttl.days,
              })
            }
          >
            {busy ? 'Creating…' : 'Create'}
          </Button>
        </>
      }
    >
      <Field id="icn-name" label="Name" error={problems.at('name')}>
        <TextInput
          id="icn-name"
          state={problems.at('name') ? 'error' : 'default'}
          aria-invalid={problems.at('name') ? true : undefined}
          value={name}
          maxLength={80}
          autoComplete="off"
          onValueChange={(value) => edited(() => setName(value))}
        />
      </Field>
      <DomainsField
        value={domains}
        error={problems.at('domains')}
        onChange={(value) => edited(() => setDomains(value))}
      />
      <ReachChoices
        opensThreads={opensThreads}
        sharesPeople={sharesPeople}
        onOpensThreads={setOpensThreads}
        onSharesPeople={setSharesPeople}
      />
      <LifetimeField value={lifetime} invalid={ttl.invalid} onChange={setLifetime} />
    </DialogShell>
  )
}

interface Draft {
  name: string
  enabled: boolean
  domains: string
  opensThreads: boolean
  sharesPeople: boolean
  answersFirst: boolean
  timeout: string
  filingCap: string
  commentCap: string
}

function draftOf(c: IssueConnector): Draft {
  return {
    name: c.name,
    enabled: c.enabled,
    domains: c.match_email_domains.join('\n'),
    opensThreads: c.opens_threads,
    sharesPeople: c.shares_people,
    answersFirst: c.answers_first,
    timeout: String(c.answer_timeout_minutes),
    filingCap: String(c.filing_cap_per_min),
    commentCap: String(c.comment_cap_per_min),
  }
}

function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, i) => item === b[i])
}

function changesOf(c: IssueConnector, d: Draft): ConnectorChanges | null {
  const timeout = d.answersFirst
    ? wholeNumber(d.timeout, MIN_TIMEOUT, MAX_TIMEOUT)
    : c.answer_timeout_minutes
  const filing = wholeNumber(d.filingCap, 1, MAX_CAP)
  const comment = wholeNumber(d.commentCap, 1, MAX_CAP)
  if (timeout === null || filing === null || comment === null || !d.name.trim()) return null
  const domains = parseDomains(d.domains)
  const out: ConnectorChanges = {}
  if (d.name.trim() !== c.name) out.name = d.name.trim()
  if (d.enabled !== c.enabled) out.enabled = d.enabled
  if (!sameList(domains, c.match_email_domains)) out.match_email_domains = domains
  if (d.opensThreads !== c.opens_threads) out.opens_threads = d.opensThreads
  if (d.sharesPeople !== c.shares_people) out.shares_people = d.sharesPeople
  if (d.answersFirst !== c.answers_first) out.answers_first = d.answersFirst
  if (timeout !== c.answer_timeout_minutes) out.answer_timeout_minutes = timeout
  if (filing !== c.filing_cap_per_min) out.filing_cap_per_min = filing
  if (comment !== c.comment_cap_per_min) out.comment_cap_per_min = comment
  return out
}

function consequences(changes: ConnectorChanges): string[] {
  const lines: string[] = []
  if (changes.enabled === false)
    lines.push(
      'It will be turned off: it can’t file reports, post comments or read its feed until you turn it back on.',
    )
  if (changes.shares_people === true)
    lines.push(
      'It is told the names and email addresses of the people in each report’s team, and the reporter’s email.',
    )
  return lines
}

function NumberField({
  id,
  label,
  value,
  min,
  max,
  help,
  onChange,
}: {
  id: string
  label: string
  value: string
  min: number
  max: number
  help: string
  onChange: (value: string) => void
}) {
  const invalid = wholeNumber(value, min, max) === null
  return (
    <Field
      id={id}
      label={label}
      help={help}
      error={
        invalid
          ? `Enter a whole number from ${formatNumber(min)} to ${formatNumber(max)}.`
          : undefined
      }
    >
      <TextInput
        id={id}
        state={invalid ? 'error' : 'default'}
        aria-invalid={invalid ? true : undefined}
        inputMode="numeric"
        autoComplete="off"
        value={value}
        onValueChange={onChange}
      />
    </Field>
  )
}

export function EditConnectorDialog({
  connector,
  triage,
  activateHint,
  busy,
  problems,
  resumed,
  onEdit,
  onCancel,
  onSave,
  onResume,
}: {
  connector: IssueConnector | null
  triage: boolean
  activateHint: string
  busy: boolean
  problems: PlacedErrors
  resumed: boolean
  onEdit: () => void
  onCancel: () => void
  onSave: (connector: IssueConnector, changes: ConnectorChanges) => void
  onResume: (connector: IssueConnector) => void
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [reviewing, setReviewing] = useState(false)
  useEffect(() => {
    setDraft(connector ? draftOf(connector) : null)
    setReviewing(false)
  }, [connector])
  const answersProblem = problems.at('answers_first')
  const fieldProblem = problems.at('name') ?? problems.at('domains') ?? answersProblem
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    onEdit()
    setDraft((current) => (current ? { ...current, [key]: value } : current))
  }
  const changes = connector && draft ? changesOf(connector, draft) : null
  const empty = changes !== null && Object.keys(changes).length === 0
  const warnings = changes ? consequences(changes) : []
  const save = () => {
    if (!connector || !changes) return
    if (warnings.length > 0 && !reviewing) {
      setReviewing(true)
      return
    }
    onSave(connector, changes)
  }
  const reason =
    changes === null ? 'Fix the fields marked in red.' : empty ? 'Nothing changed yet.' : undefined
  const showAnswersFirst = triage || connector?.answers_first === true
  return (
    <>
      <ConfirmAction
        open={connector !== null && reviewing}
        title={`Save the changes to ${connector?.name ?? ''}?`}
        body={
          <>
            {warnings.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </>
        }
        tone={changes?.enabled === false ? 'danger' : 'primary'}
        confirmLabel="Save anyway"
        busyLabel="Saving…"
        busy={busy}
        error={problems.rest ?? fieldProblem}
        cancelLabel="Back"
        onCancel={() => setReviewing(false)}
        onConfirm={save}
      />
      <DialogShell
        open={connector !== null && draft !== null && !reviewing}
        title={`Edit ${connector?.name ?? ''}`}
        initialFocusId="icn-edit-name"
        error={problems.rest}
        dirty={changes === null || !empty}
        onDismiss={onCancel}
        actions={
          <>
            <Button variant="invisible" onClick={onCancel} disabled={busy}>
              Cancel
            </Button>
            <Button variant="primary" disabled={busy} disabledReason={reason} onClick={save}>
              {busy ? 'Saving…' : 'Save'}
            </Button>
          </>
        }
      >
        {draft && (
          <>
            {connector?.filing_paused_at && !resumed && (
              <Note
                tone="warn"
                heading="Filing is paused"
                actions={[{ label: 'Resume filing', onClick: () => onResume(connector) }]}
              >
                {pausedReason(connector)} New reports it files are refused until you resume filing.
              </Note>
            )}
            {connector && !connector.service_account_active && (
              <Note tone="neutral" heading="Its service account is deactivated">
                It can’t file reports, post comments or read its feed until the account is active
                again. {activateHint}
              </Note>
            )}
            <Field id="icn-edit-name" label="Name" error={problems.at('name')}>
              <TextInput
                id="icn-edit-name"
                state={problems.at('name') ? 'error' : 'default'}
                aria-invalid={problems.at('name') ? true : undefined}
                value={draft.name}
                maxLength={80}
                autoComplete="off"
                onValueChange={(value) => set('name', value)}
              />
            </Field>
            <Checkbox
              checked={draft.enabled}
              description="When unticked, it can’t file reports, post comments or read its feed."
              onCheckedChange={(on) => set('enabled', on === true)}
            >
              Turned on
            </Checkbox>
            <DomainsField
              value={draft.domains}
              error={problems.at('domains')}
              onChange={(value) => set('domains', value)}
            />
            <ReachChoices
              opensThreads={draft.opensThreads}
              sharesPeople={draft.sharesPeople}
              onOpensThreads={(on) => set('opensThreads', on)}
              onSharesPeople={(on) => set('sharesPeople', on)}
            />
            {showAnswersFirst && (
              <>
                <FormGroup state={answersProblem ? 'error' : 'default'}>
                  <Checkbox
                    checked={draft.answersFirst}
                    description="Each report waits for this Issue Connector’s answer before it reaches its responder."
                    onCheckedChange={(on) => set('answersFirst', on === true)}
                  >
                    Answer each report first
                  </Checkbox>
                  {answersProblem && (
                    <FormGroup.Error role="alert">{answersProblem}</FormGroup.Error>
                  )}
                </FormGroup>
                {draft.answersFirst && (
                  <NumberField
                    id="icn-timeout"
                    label="Minutes a report waits for the answer"
                    value={draft.timeout}
                    min={MIN_TIMEOUT}
                    max={MAX_TIMEOUT}
                    help={`From ${MIN_TIMEOUT} to ${MAX_TIMEOUT}.`}
                    onChange={(value) => set('timeout', value)}
                  />
                )}
              </>
            )}
            <NumberField
              id="icn-filing-cap"
              label="Most reports a minute"
              value={draft.filingCap}
              min={1}
              max={MAX_CAP}
              help={`From 1 to ${formatNumber(MAX_CAP)}; a new Issue Connector starts at 20. Over it twice within 10 minutes, its filing pauses until you choose Resume filing.`}
              onChange={(value) => set('filingCap', value)}
            />
            <NumberField
              id="icn-comment-cap"
              label="Most comments a minute"
              value={draft.commentCap}
              min={1}
              max={MAX_CAP}
              help={`From 1 to ${formatNumber(MAX_CAP)}; a new Issue Connector starts at 120. Comments over it are refused until the minute is up.`}
              onChange={(value) => set('commentCap', value)}
            />
          </>
        )}
      </DialogShell>
    </>
  )
}

export function RotateTokenDialog({
  connector,
  busy,
  error,
  onCancel,
  onRotate,
}: {
  connector: IssueConnector | null
  busy: boolean
  error?: string
  onCancel: () => void
  onRotate: (connector: IssueConnector, expiresInDays: number | null) => void
}) {
  const [lifetime, setLifetime] = useState('')
  useEffect(() => {
    if (connector) setLifetime('')
  }, [connector])
  const ttl = lifetimeOf(lifetime)
  return (
    <ConfirmAction
      open={connector !== null}
      title={`Rotate the token of ${connector?.name ?? ''}?`}
      body="Every token it holds stops working at once. The new one is shown once."
      tone="danger"
      confirmLabel="Rotate token"
      busyLabel="Rotating…"
      busy={busy}
      confirmDisabled={ttl.invalid}
      confirmDisabledReason="Fix the token lifetime."
      error={error}
      onCancel={onCancel}
      onConfirm={() => connector && onRotate(connector, ttl.days)}
    >
      <LifetimeField value={lifetime} invalid={ttl.invalid} onChange={setLifetime} />
    </ConfirmAction>
  )
}

export function TokenShownOnce({
  result,
  onClose,
}: {
  result: ConnectorWithToken
  onClose: () => void
}) {
  const { token, connector, revoked_tokens: revoked } = result
  return (
    <ResultDialog title={`Token for ${connector.name}`} closeLabel="Done" onClose={onClose}>
      <Note tone="warn" heading="Copy this token now">
        It is shown only once. Give it to whoever runs this Issue Connector.
      </Note>
      <CopyValue label="Token" value={token.token} secret />
      <p>
        {token.expires_at ? (
          <>
            Expires <Timestamp value={token.expires_at} mode="absolute" />.
          </>
        ) : (
          'It does not expire.'
        )}
        {revoked === 1 && ' The earlier token stopped working.'}
        {revoked > 1 && ` The ${pluralize(revoked, 'earlier token')} stopped working.`}
      </p>
    </ResultDialog>
  )
}
