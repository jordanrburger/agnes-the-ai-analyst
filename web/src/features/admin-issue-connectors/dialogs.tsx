import { Checkbox, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState, type ReactNode } from 'react'
import type { PlacedErrors } from '../../api/errorMessages'
import { ConfirmAction, CopyValue, ResultDialog, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { ConnectorChanges, ConnectorWithToken, IssueConnector, NewConnector } from './api'

const MAX_TTL_DAYS = 365
const MAX_CAP = 10_000
const MIN_TIMEOUT = 1
const MAX_TIMEOUT = 120

const SHARES_PEOPLE_HELP =
  'Tell it the names and email addresses of the people in the team that holds each report, and the reporter’s email.'

function parseDomains(text: string): string[] {
  return text
    .split(/[\s,]+/)
    .map((part) => part.trim())
    .filter(Boolean)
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
      <Textarea id="icn-domains" value={value} placeholder="example.com" onValueChange={onChange} />
    </Field>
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
      help="Leave empty for the instance default."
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
  onCancel,
  onCreate,
}: {
  open: boolean
  busy: boolean
  problems: PlacedErrors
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
  return (
    <ConfirmAction
      open={open}
      title="New Issue Connector"
      body="Its token is shown once, after you create it. Give it to whoever runs the connector."
      tone="primary"
      confirmLabel="Create"
      busyLabel="Creating…"
      busy={busy}
      confirmDisabled={!name.trim() || ttl.invalid}
      confirmDisabledReason={!name.trim() ? 'Name the connector first.' : 'Fix the token lifetime.'}
      initialFocusId="icn-name"
      error={problems.rest}
      onCancel={onCancel}
      onConfirm={() =>
        onCreate({
          name: name.trim(),
          match_email_domains: parseDomains(domains),
          opens_threads: opensThreads,
          shares_people: sharesPeople,
          token_expires_in_days: ttl.days,
        })
      }
    >
      <Field id="icn-name" label="Name" error={problems.at('name')}>
        <TextInput
          id="icn-name"
          value={name}
          maxLength={80}
          autoComplete="off"
          onValueChange={setName}
        />
      </Field>
      <DomainsField value={domains} error={problems.at('domains')} onChange={setDomains} />
      <Checkbox
        checked={opensThreads}
        description="The report form then says the report is also posted there."
        onCheckedChange={(on) => setOpensThreads(on === true)}
      >
        Open a thread for each report filed here
      </Checkbox>
      <Checkbox
        checked={sharesPeople}
        description={SHARES_PEOPLE_HELP}
        onCheckedChange={(on) => setSharesPeople(on === true)}
      >
        Share people with the connector
      </Checkbox>
      <LifetimeField value={lifetime} invalid={ttl.invalid} onChange={setLifetime} />
    </ConfirmAction>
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

export function changesOf(c: IssueConnector, d: Draft): ConnectorChanges | null {
  const timeout = wholeNumber(d.timeout, MIN_TIMEOUT, MAX_TIMEOUT)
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

function consequences(c: IssueConnector, changes: ConnectorChanges): string[] {
  const lines: string[] = []
  if (changes.enabled === false && c.enabled)
    lines.push('Turned off, the connector’s calls are refused until you turn it back on.')
  if (changes.shares_people === true && !c.shares_people)
    lines.push(
      'The connector is told the names and email addresses of the people in each report’s team, and the reporter’s email.',
    )
  return lines
}

function NumberField({
  id,
  label,
  value,
  min,
  max,
  onChange,
}: {
  id: string
  label: string
  value: string
  min: number
  max: number
  onChange: (value: string) => void
}) {
  const invalid = wholeNumber(value, min, max) === null
  return (
    <Field
      id={id}
      label={label}
      error={invalid ? `Enter a whole number from ${min} to ${max}.` : undefined}
    >
      <TextInput
        id={id}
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
  busy,
  problems,
  onCancel,
  onSave,
}: {
  connector: IssueConnector | null
  triage: boolean
  busy: boolean
  problems: PlacedErrors
  onCancel: () => void
  onSave: (connector: IssueConnector, changes: ConnectorChanges) => void
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [reviewing, setReviewing] = useState(false)
  useEffect(() => {
    setDraft(connector ? draftOf(connector) : null)
    setReviewing(false)
  }, [connector])
  const fieldProblem = problems.at('name') ?? problems.at('domains') ?? problems.at('answers_first')
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    setDraft((current) => (current ? { ...current, [key]: value } : current))
  const changes = connector && draft ? changesOf(connector, draft) : null
  const empty = changes !== null && Object.keys(changes).length === 0
  const warnings = connector && changes ? consequences(connector, changes) : []
  const save = () => {
    if (!connector || !changes) return
    if (warnings.length > 0 && !reviewing) {
      setReviewing(true)
      return
    }
    onSave(connector, changes)
  }
  const showAnswersFirst = triage || connector?.answers_first === true
  return (
    <ConfirmAction
      open={connector !== null && draft !== null}
      title={
        reviewing ? `Save the changes to ${connector?.name}?` : `Edit ${connector?.name ?? ''}`
      }
      body={
        reviewing ? (
          <>
            {warnings.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </>
        ) : undefined
      }
      tone={reviewing && changes?.enabled === false ? 'danger' : 'primary'}
      confirmLabel={reviewing ? 'Save anyway' : 'Save'}
      busyLabel="Saving…"
      busy={busy}
      confirmDisabled={changes === null || empty}
      confirmDisabledReason={
        changes === null ? 'Fix the fields marked in red.' : 'Nothing changed yet.'
      }
      initialFocusId={reviewing ? undefined : 'icn-edit-name'}
      error={reviewing ? (problems.rest ?? fieldProblem) : problems.rest}
      onCancel={reviewing ? () => setReviewing(false) : onCancel}
      cancelLabel={reviewing ? 'Back' : undefined}
      onConfirm={save}
    >
      {draft && !reviewing && (
        <>
          <Field id="icn-edit-name" label="Name" error={problems.at('name')}>
            <TextInput
              id="icn-edit-name"
              value={draft.name}
              maxLength={80}
              autoComplete="off"
              onValueChange={(value) => set('name', value)}
            />
          </Field>
          <Checkbox
            checked={draft.enabled}
            description="Turned off, its calls are refused."
            onCheckedChange={(on) => set('enabled', on === true)}
          >
            Turned on
          </Checkbox>
          <DomainsField
            value={draft.domains}
            error={problems.at('domains')}
            onChange={(value) => set('domains', value)}
          />
          <Checkbox
            checked={draft.opensThreads}
            description="The report form then says the report is also posted there."
            onCheckedChange={(on) => set('opensThreads', on === true)}
          >
            Open a thread for each report filed here
          </Checkbox>
          <Checkbox
            checked={draft.sharesPeople}
            description={SHARES_PEOPLE_HELP}
            onCheckedChange={(on) => set('sharesPeople', on === true)}
          >
            Share people with the connector
          </Checkbox>
          {showAnswersFirst && (
            <>
              <FormGroup state={problems.at('answers_first') ? 'error' : 'default'}>
                <Checkbox
                  checked={draft.answersFirst}
                  description="Each report waits for the connector’s answer before it reaches its responder."
                  onCheckedChange={(on) => set('answersFirst', on === true)}
                >
                  Answer each report first
                </Checkbox>
                {problems.at('answers_first') && (
                  <FormGroup.Error role="alert">{problems.at('answers_first')}</FormGroup.Error>
                )}
              </FormGroup>
              {draft.answersFirst && (
                <NumberField
                  id="icn-timeout"
                  label="Minutes a report waits for the answer"
                  value={draft.timeout}
                  min={MIN_TIMEOUT}
                  max={MAX_TIMEOUT}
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
            onChange={(value) => set('filingCap', value)}
          />
          <NumberField
            id="icn-comment-cap"
            label="Most comments a minute"
            value={draft.commentCap}
            min={1}
            max={MAX_CAP}
            onChange={(value) => set('commentCap', value)}
          />
        </>
      )}
    </ConfirmAction>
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
      body="Every token this connector holds stops working at once. The new one is shown once."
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
      <p>This token is shown once. Copy it now and give it to whoever runs the connector.</p>
      <CopyValue label="Token" value={token.token} secret />
      <p>
        {token.expires_at ? (
          <>
            Expires <Timestamp value={token.expires_at} mode="absolute" />.
          </>
        ) : (
          'It does not expire.'
        )}
        {revoked > 0 && ` ${pluralize(revoked, 'earlier token')} stopped working.`}
      </p>
    </ResultDialog>
  )
}
