import {
  Button,
  ButtonInline,
  Checkbox,
  FileUpload,
  FormGroup,
  Label,
  TextInput,
  Textarea,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { DialogShell, FactList, Note, SidePanelSection, StateView, Timestamp } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { formatTimestamp } from '../../patterns/timeFormat'
import { toast } from '../../patterns/toast'
import type { AdminDataSourcesClient } from './api'
import { PEM_ACCEPT, pemCheck, type SpGeneratedCertificate } from './sharepoint'
import { CertificateNote, saveCertificate } from './SpCertificate'
import { VAULT_MISSING, configOf } from './SourceActions'
import {
  PROVIDERS,
  RETRY_MODES,
  TRANSPORTS,
  certificateRows,
  configRows,
  configScopeRows,
  extractionConfig,
  factsPolicyBody,
  factsPolicyText,
  redactionResult,
  scheduleChoice,
  scheduleValue,
  shardPlan,
  type RedactionResult,
  type ScheduleChoice,
} from './spSettings'
import type { DataSource, SourceConnection } from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

function message(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const detail = error.detail as { message?: unknown; error?: unknown }
    if (typeof detail.message === 'string') return detail.message
    if (typeof detail.error === 'string') return detail.error
  }
  if (error instanceof ApiError && typeof error.detail === 'string') return error.detail
  return error instanceof Error && error.message ? error.message : fallback
}

const isPgOnly = (error: unknown) => error instanceof ApiError && error.status === 501

type Dialog = 'credential' | 'config' | 'redaction' | 'shards' | null

interface Props {
  source: DataSource
  client: AdminDataSourcesClient
  connection: SourceConnection | undefined
}

export function SharePointSettings({ source, client, connection }: Props) {
  const id = source.id
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const cert = source.file_source?.certificate ?? null
  const stored = extractionConfig(connection)
  const recordKey = id
  const secret =
    (cert?.auth_method ?? (configOf(connection).auth_method as string | undefined)) ===
    'client_secret'
  const [dialog, setDialog] = useState<Dialog>(null)

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-source-connection', id] }),
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources'], exact: true }),
    ])

  const saveCrawl = async (body: { min_modified: string | null; schedule: string | null }) => {
    await client.spCrawlConfig(id, body)
    await refresh()
  }

  const rows = certificateRows(cert)
  const nextRun = source.file_source?.next_run_at
  const dateText = (v: string) => formatTimestamp(v, { mode: 'absolute', dateOnly: true })

  return (
    <>
      <SidePanelSection
        title={secret ? 'Client secret' : 'Credential'}
        end={
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => setDialog('credential')}
          >
            Update…
          </Button>
        }
      >
        {cert?.status === 'awaiting_ids' && (
          <Note tone="neutral">
            Waiting for the tenant ID and client ID from the client&apos;s IT. When they arrive,
            enter them under Add source → SharePoint → Continue an existing connection.
          </Note>
        )}
        {rows.length > 0 ? (
          <FactList
            layout="properties"
            label="Credential"
            facts={rows.map((row) => ({
              key: row.key,
              label: row.label,
              value: row.value,
              tone: row.tone,
            }))}
          />
        ) : (
          <StateView
            state="empty"
            message="No credential stored yet. Use Update… to generate or upload a certificate, or add a client secret."
          />
        )}
        {cert?.certificate_pem && (
          <ButtonInline
            onClick={() =>
              saveCertificate(cert.filename ?? `${id}.cer`, cert.certificate_pem ?? '')
            }
          >
            Download certificate
          </ButtonInline>
        )}
      </SidePanelSection>

      {connection ? (
        <>
          {source.file_source?.content_sync ? (
            <SidePanelSection
              title="Crawl schedule"
              description="The content sync keeps documents current, so this connection is not crawled on a schedule. Run now crawls by hand."
            />
          ) : (
            <SidePanelSection title="Crawl schedule">
              {forms.body(
                {
                  id: 'crawl-schedule',
                  title: 'Crawl schedule',
                  fields: [
                    {
                      kind: 'select',
                      name: 'choice',
                      label: 'Schedule',
                      options: [
                        { value: 'instance', label: 'Follow instance cadence (default)' },
                        { value: 'off', label: 'Off — manual trigger only' },
                        { value: 'custom', label: 'Custom cadence…' },
                      ],
                      help: (
                        <>
                          {stored.schedule
                            ? `Currently: ${stored.schedule} (connection).`
                            : 'Currently: following the instance-wide cadence.'}{' '}
                          {nextRun ? (
                            <>
                              Next run: <Timestamp value={nextRun} />.
                            </>
                          ) : (
                            'Next run: not scheduled.'
                          )}
                        </>
                      ),
                    },
                    {
                      kind: 'text',
                      name: 'custom',
                      label: 'Custom cadence',
                      placeholder: 'every 6h, daily 03:00, cron 0 3 * * *',
                      visibleWhen: (values) => values.choice === 'custom',
                    },
                  ],
                  revision: stored.schedule ?? '',
                  values: {
                    choice: scheduleChoice(stored.schedule),
                    custom: stored.schedule && stored.schedule !== 'off' ? stored.schedule : '',
                  },
                  submitLabel: 'Save schedule',
                  disableSubmitUntilDirty: true,
                  onSubmit: async (values) => {
                    const value = scheduleValue(
                      String(values.choice) as ScheduleChoice,
                      String(values.custom ?? ''),
                    )
                    if (value instanceof Error) throw fieldError('custom', value.message)
                    await saveCrawl({ min_modified: stored.minModified, schedule: value })
                    toast.success(
                      value === null
                        ? 'Crawl schedule set to the instance cadence.'
                        : `Crawl schedule set to ${value}.`,
                    )
                  },
                },
                recordKey,
              )}
            </SidePanelSection>
          )}
          <SidePanelSection
            title="Default crawl filter"
            description="Defaults apply to scopes that do not set their own value."
          >
            {forms.body(
              {
                id: 'crawl-filter',
                title: 'Default crawl filter',
                fields: [
                  {
                    kind: 'text',
                    type: 'date',
                    name: 'since',
                    label: 'Crawl documents modified since',
                    help: `${
                      stored.minModified
                        ? `Currently: documents modified on/after ${dateText(stored.minModified)}.`
                        : 'Currently: no default filter — a scope without its own filter is crawled unfiltered.'
                    } Leave empty and save to remove the filter. Widening this date later needs “List every folder again” on the next crawl.`,
                  },
                ],
                revision: stored.minModified ?? '',
                values: { since: stored.minModified ?? '' },
                submitLabel: 'Save filter',
                disableSubmitUntilDirty: true,
                onSubmit: async (values) => {
                  const since = String(values.since ?? '') || null
                  await saveCrawl({ min_modified: since, schedule: stored.schedule })
                  toast.success(
                    since ? `Crawl filter set to ${dateText(since)}.` : 'Crawl filter cleared.',
                  )
                },
              },
              recordKey,
            )}
          </SidePanelSection>
          <SidePanelSection title="Claim extraction policy">
            {forms.body(
              {
                id: 'claim-policy',
                title: 'Claim extraction policy',
                fields: [
                  { kind: 'select', name: 'retry_mode', label: 'Retry', options: RETRY_MODES },
                  { kind: 'select', name: 'transport', label: 'Transport', options: TRANSPORTS },
                  { kind: 'select', name: 'provider', label: 'Provider', options: PROVIDERS },
                  {
                    kind: 'text',
                    name: 'vertex_region',
                    label: 'Vertex region',
                    visibleWhen: (values) => values.provider === 'vertex',
                  },
                ],
                revision: JSON.stringify(stored.facts),
                values: stored.facts,
                disableSubmitUntilDirty: true,
                onSubmit: async (values) => {
                  const saved = await client.spFactsConfig(
                    id,
                    factsPolicyBody({
                      retry_mode: String(values.retry_mode ?? ''),
                      transport: String(values.transport ?? ''),
                      provider: String(values.provider ?? ''),
                      vertex_region:
                        values.provider === 'vertex'
                          ? String(values.vertex_region ?? '')
                          : undefined,
                    }),
                  )
                  await refresh()
                  toast.success('Claim extraction policy saved.', {
                    description: factsPolicyText(saved),
                  })
                },
              },
              recordKey,
            )}
          </SidePanelSection>
          {forms.guard}
        </>
      ) : (
        <SidePanelSection title="Crawl and claim extraction settings">
          <StateView state="loading" message="Loading the connection settings…" />
        </SidePanelSection>
      )}

      <SidePanelSection
        title="Configuration"
        description="Read-only view of the effective configuration; settings fixed at deploy time are marked."
        end={
          <>
            <ButtonInline onClick={() => setDialog('config')}>View configuration</ButtonInline>
            <ButtonInline onClick={() => setDialog('redaction')}>Preview redaction…</ButtonInline>
            <ButtonInline onClick={() => setDialog('shards')}>Preview shards…</ButtonInline>
          </>
        }
      />

      {dialog === 'credential' && (
        <CredentialDialog
          client={client}
          connectionId={id}
          secret={secret}
          stored={Boolean(connection?.has_secret) || cert?.origin === 'env'}
          onClose={() => setDialog(null)}
          onSaved={() => void refresh()}
        />
      )}
      {dialog === 'config' && (
        <ConfigDialog client={client} connectionId={id} onClose={() => setDialog(null)} />
      )}
      {dialog === 'redaction' && (
        <RedactionDialog client={client} onClose={() => setDialog(null)} />
      )}
      {dialog === 'shards' && (
        <ShardPreviewDialog client={client} connectionId={id} onClose={() => setDialog(null)} />
      )}
    </>
  )
}

function fieldError(field: string, text: string): ApiError {
  return new ApiError(text, 400, [{ field, message: text }])
}

function CredentialDialog({
  client,
  connectionId,
  secret,
  stored,
  onClose,
  onSaved,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  secret: boolean
  stored: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [generated, setGenerated] = useState<SpGeneratedCertificate | null>(null)
  const [uploading, setUploading] = useState(secret)
  const check = secret ? null : pemCheck(value)
  const generate = () => {
    setBusy(true)
    setError(null)
    client
      .spGenerateCertificate(connectionId, stored)
      .then((certificate) => {
        setGenerated(certificate)
        saveCertificate(certificate.filename, certificate.certificate_pem, false)
        onSaved()
      })
      .catch((e: unknown) =>
        setError(
          e instanceof ApiError && message(e, '').startsWith('vault_key_not_configured')
            ? VAULT_MISSING
            : `Failed: ${message(e, 'unknown error')}`,
        ),
      )
      .finally(() => setBusy(false))
  }
  if (generated)
    return (
      <DialogShell
        open
        title="Send the new certificate to IT"
        onDismiss={onClose}
        actions={
          <Button type="button" variant="primary" onClick={onClose}>
            Done
          </Button>
        }
      >
        <CertificateNote certificate={generated} />
      </DialogShell>
    )
  const save = () => {
    if (!value.trim()) {
      setError(secret ? 'Paste the client secret first.' : 'Paste a certificate first.')
      return
    }
    if (check && !check.ok) {
      setError(check.text)
      return
    }
    setBusy(true)
    client
      .storeSecret(connectionId, value, 'storage')
      .then(() => {
        toast.success(secret ? 'Client secret updated.' : 'Certificate updated.')
        onSaved()
        onClose()
      })
      .catch((e: unknown) =>
        setError(
          e instanceof ApiError && e.status === 409
            ? VAULT_MISSING
            : `Failed: ${message(e, 'unknown error')}`,
        ),
      )
      .finally(() => setBusy(false))
  }
  if (!uploading)
    return (
      <DialogShell
        open
        title={stored ? "Replace this connection's certificate?" : 'Create certificate'}
        onDismiss={onClose}
        error={error ?? undefined}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="button"
              variant={stored ? 'danger' : 'primary'}
              disabled={busy}
              onClick={generate}
            >
              {busy ? 'Generating…' : stored ? 'Generate and replace' : 'Generate certificate'}
            </Button>
          </>
        }
      >
        <p>
          {stored ? 'The stored certificate and its private key are deleted. ' : ''}
          The server creates a new key pair and keeps the private key in its vault. You download
          only the public certificate (.cer) for the client&apos;s IT.
          {stored &&
            ' The connection stops reading SharePoint until they upload it to the app registration.'}
        </p>
        <ButtonInline onClick={() => setUploading(true)}>
          Upload your own certificate instead
        </ButtonInline>
      </DialogShell>
    )
  return (
    <DialogShell
      open
      title={secret ? 'Update client secret' : 'Upload your own certificate'}
      onDismiss={onClose}
      error={error ?? undefined}
      initialFocusId="sp-credential"
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={busy} onClick={save}>
            {busy ? 'Saving…' : secret ? 'Save secret' : 'Save certificate'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sp-credential">
          {secret ? 'New Entra client secret' : 'Certificate and private key (PEM)'}
        </Label>
        {secret ? (
          <TextInput
            id="sp-credential"
            type="password"
            value={value}
            onValueChange={setValue}
            autoComplete="off"
          />
        ) : (
          <Textarea
            id="sp-credential"
            value={value}
            onValueChange={setValue}
            minRows={5}
            maxRows={10}
            placeholder="-----BEGIN CERTIFICATE----- … -----BEGIN PRIVATE KEY-----"
            spellCheck={false}
          />
        )}
        <FormGroup.Help>
          {secret
            ? 'Stored write-only in the server vault.'
            : `The certificate followed by its unencrypted (PKCS#8) private key, stored write-only in the server vault.${stored ? ' Saving replaces the stored certificate; the connection stops reading SharePoint until the app registration has the matching one.' : ''}`}
        </FormGroup.Help>
      </FormGroup>
      {!secret && (
        <FileUpload
          accept={PEM_ACCEPT}
          multiple
          onFilesChange={(files) =>
            void Promise.all(files.map((f) => f.text())).then((texts) => setValue(texts.join('\n')))
          }
        >
          <FileUpload.DropZone inputId="sp-credential-file" />
        </FileUpload>
      )}
      {check && <Note tone={check.ok ? 'neutral' : 'warn'}>{check.text}</Note>}
      {!secret && (
        <ButtonInline onClick={() => setUploading(false)}>
          Generate one on the server instead
        </ButtonInline>
      )}
    </DialogShell>
  )
}

function CloseButton({ onClose }: { onClose: () => void }) {
  return (
    <Button type="button" variant="invisible" onClick={onClose}>
      Close
    </Button>
  )
}

function ConfigDialog({
  client,
  connectionId,
  onClose,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  onClose: () => void
}) {
  const query = useQuery({
    queryKey: ['admin-data-sources', 'sp-extraction-config', connectionId],
    queryFn: () => client.spExtractionConfig(connectionId),
    retry: false,
  })
  const rows = query.data ? configRows(query.data) : []
  const scopes = query.data ? configScopeRows(query.data) : []
  return (
    <DialogShell
      open
      size="large"
      title="Configuration"
      onDismiss={onClose}
      actions={<CloseButton onClose={onClose} />}
    >
      {query.data ? (
        <>
          <FactList
            layout="properties"
            label="Effective configuration"
            facts={rows.map((row) => ({
              key: row.key,
              label: row.label,
              title: row.locked ?? undefined,
              value: `${row.value}${row.origin ? ` · ${row.origin}` : ''}${row.locked ? ' · deploy-time' : ''}`,
            }))}
          />
          {scopes.length > 0 ? (
            <FactList
              layout="properties"
              label="Scopes"
              facts={scopes.map((s) => ({
                key: s.key,
                label: s.path,
                value: s.text,
                tone: s.warn ? 'warn' : undefined,
              }))}
            />
          ) : (
            <StateView state="empty" message="No confirmed scopes yet." />
          )}
        </>
      ) : (
        <StateView
          state={query.isError ? 'failed' : 'loading'}
          message={
            query.isError
              ? isPgOnly(query.error)
                ? 'This needs a Postgres backend — this instance records no crawls.'
                : `Couldn’t load this configuration — ${message(query.error, 'unknown error')}.`
              : 'Loading the configuration…'
          }
        />
      )}
    </DialogShell>
  )
}

function RedactionDialog({
  client,
  onClose,
}: {
  client: AdminDataSourcesClient
  onClose: () => void
}) {
  const [text, setText] = useState('')
  const [llm, setLlm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<RedactionResult | null>(null)
  const run = () => {
    if (!text.trim()) {
      setError('Paste a sample first.')
      return
    }
    setBusy(true)
    setError(null)
    client
      .spRedactionPreview(text, llm)
      .then((body) => setResult(redactionResult(body)))
      .catch((e: unknown) => setError(message(e, 'The preview failed.')))
      .finally(() => setBusy(false))
  }
  return (
    <DialogShell
      open
      size="large"
      title="Preview redaction"
      onDismiss={onClose}
      error={error ?? undefined}
      actions={
        <>
          <CloseButton onClose={onClose} />
          <Button type="button" variant="primary" disabled={busy} onClick={run}>
            {busy ? (llm ? 'Running the LLM detector…' : 'Redacting…') : 'Preview redaction'}
          </Button>
        </>
      }
    >
      <p>
        Paste a sample and see exactly what a crawl would redact — before it runs over thousands of
        documents. Nothing is stored.
      </p>
      <FormGroup>
        <Label htmlFor="sp-redaction-sample">Sample</Label>
        <Textarea
          id="sp-redaction-sample"
          value={text}
          onValueChange={setText}
          minRows={6}
          maxRows={14}
          placeholder="Paste a representative page here…"
        />
      </FormGroup>
      <Checkbox id="sp-redaction-llm" checked={llm} onCheckedChange={(on) => setLlm(on === true)}>
        Also run the LLM detector — spends tokens on every preview (about one call per 30k
        characters)
      </Checkbox>
      {result && (
        <>
          <Textarea
            aria-label="Redacted text"
            value={result.text}
            readOnly
            minRows={6}
            maxRows={14}
          />
          <FactList
            layout="properties"
            label="Redactions"
            facts={
              result.counts.length
                ? result.counts.map((c) => ({ key: c.kind, label: c.kind, value: `× ${c.count}` }))
                : [{ label: 'Redactions', value: 'Nothing in this sample matched any detector.' }]
            }
          />
          <p>{result.footer}</p>
        </>
      )}
    </DialogShell>
  )
}

export function ShardPreviewDialog({
  client,
  connectionId,
  onClose,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  onClose: () => void
}) {
  const [since, setSince] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [plan, setPlan] = useState<ReturnType<typeof shardPlan> | null>(null)
  const preview = () => {
    setBusy(true)
    setError(null)
    client
      .spShardPlan(connectionId, since)
      .then((body) => setPlan(shardPlan(body)))
      .catch((e: unknown) => setError(message(e, 'The shard plan could not be computed.')))
      .finally(() => setBusy(false))
  }
  return (
    <DialogShell
      open
      size="large"
      title="Preview shards"
      onDismiss={onClose}
      error={error ?? undefined}
      actions={
        <>
          <CloseButton onClose={onClose} />
          <Button type="button" variant="primary" disabled={busy} onClick={preview}>
            {busy ? 'Computing…' : 'Preview shards'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sp-shard-since">Only count documents modified on/after (optional)</Label>
        <TextInput id="sp-shard-since" type="date" value={since} onValueChange={setSince} />
        <FormGroup.Help>
          Reads live document counts, so this can take a few seconds. The plan runs automatically
          the next time a crawl is triggered — nothing to create or apply here.
        </FormGroup.Help>
      </FormGroup>
      {plan &&
        (plan.inline ? (
          <Note tone="neutral">
            {`This site would stay a single ordinary crawl — no sharding needed (target ${plan.targetDocs} documents per shard).`}
          </Note>
        ) : (
          <>
            <FactList
              layout="properties"
              label="Shards"
              facts={plan.shards.map((s) => ({
                key: s.key,
                label: s.label,
                value: `≈ ${formatNumber(s.expected)} documents · ${pluralize(s.units, 'unit')}`,
              }))}
            />
            <p>{`Total expected documents across shards (≈, never exact): ${formatNumber(plan.total)}`}</p>
            {plan.looseFiles.length > 0 && (
              <Note tone="neutral">
                {`${pluralize(plan.looseFiles.length, 'document sits', 'documents sit')} directly at a drive root — covered by the remainder shard at crawl time: ${plan.looseFiles.slice(0, 10).join(', ')}${plan.looseFiles.length > 10 ? ', …' : ''}`}
              </Note>
            )}
          </>
        ))}
      {plan && plan.errors.length > 0 && (
        <Note tone="warn" heading="Some scopes could not be counted">
          {plan.errors.join('; ')}
        </Note>
      )}
    </DialogShell>
  )
}
