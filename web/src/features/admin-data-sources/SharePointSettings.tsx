import {
  Button,
  ButtonInline,
  Checkbox,
  FileUpload,
  FormGroup,
  Label,
  Select,
  TextInput,
  Textarea,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  CopyValue,
  DialogShell,
  FactList,
  Note,
  SidePanelSection,
  StateView,
  Timestamp,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AdminDataSourcesClient } from './api'
import { PEM_ACCEPT, pemCheck } from './sharepoint'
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

export function SharePointSettings(props: Props) {
  const seed = props.connection ? JSON.stringify(rawExtraction(props.connection)) : ''
  return <SettingsBody key={`${props.source.id}:${seed}`} {...props} />
}

function SettingsBody({ source, client, connection }: Props) {
  const id = source.id
  const queryClient = useQueryClient()
  const cert = source.file_source?.certificate ?? null
  const stored = extractionConfig(connection)
  const [dialog, setDialog] = useState<Dialog>(null)
  const [choice, setChoice] = useState<ScheduleChoice>(scheduleChoice(stored.schedule))
  const [custom, setCustom] = useState(
    stored.schedule && stored.schedule !== 'off' ? stored.schedule : '',
  )
  const [since, setSince] = useState(stored.minModified ?? '')
  const [facts, setFacts] = useState(stored.facts)
  const [factsSaved, setFactsSaved] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-source-connection', id] }),
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources'], exact: true }),
    ])

  const saveCrawl = (minModified: string | null, schedule: string | null, done: string) => {
    setBusy(true)
    client
      .spCrawlConfig(id, { min_modified: minModified, schedule })
      .then(async () => {
        toast.success(done)
        await refresh()
      })
      .catch((e: unknown) =>
        toast.error(`Couldn’t save the crawl schedule or filter: ${message(e, 'unknown error')}`),
      )
      .finally(() => setBusy(false))
  }

  const saveSchedule = () => {
    const value = scheduleValue(choice, custom)
    if (value instanceof Error) {
      toast.error(value.message)
      return
    }
    saveCrawl(
      stored.minModified,
      value,
      value === null
        ? 'Crawl schedule set to the instance cadence.'
        : `Crawl schedule set to ${value}.`,
    )
  }

  const saveFilter = (clear: boolean) => {
    if (!clear && !since) {
      toast.error('Pick a date first, or use Clear to remove the filter.')
      return
    }
    saveCrawl(
      clear ? null : since,
      stored.schedule,
      clear ? 'Crawl filter cleared.' : `Crawl filter set to ${since}.`,
    )
  }

  const saveFacts = () => {
    setBusy(true)
    client
      .spFactsConfig(id, factsPolicyBody(facts))
      .then(async (body) => {
        toast.success('Claim extraction policy saved.')
        setFactsSaved(factsPolicyText(body))
        await refresh()
      })
      .catch((e: unknown) =>
        toast.error(`Couldn’t save the claim extraction policy: ${message(e, 'unknown error')}`),
      )
      .finally(() => setBusy(false))
  }

  const rows = certificateRows(cert)
  const nextRun = source.file_source?.next_run_at

  return (
    <>
      <SidePanelSection
        title={cert?.auth_method === 'client_secret' ? 'Client secret' : 'Credential'}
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
        {rows.length > 0 ? (
          <FactList
            layout="properties"
            label="Credential"
            facts={rows
              .filter((row) => row.key !== 'thumbprint' || !cert?.thumbprint_x5t)
              .map((row) => ({ key: row.key, label: row.label, value: row.value, tone: row.tone }))}
          />
        ) : (
          <StateView state="empty" message="No credential details yet." />
        )}
        {cert?.thumbprint_x5t && <CopyValue label="Thumbprint" value={cert.thumbprint_x5t} />}
      </SidePanelSection>

      <SidePanelSection
        title="Crawl schedule and filter"
        description="Defaults apply to folders that do not set their own value."
      >
        <FormGroup>
          <Label>Crawl schedule</Label>
          <Select
            aria-label="Crawl schedule"
            items={[
              { value: 'instance', label: 'Follow instance cadence (default)' },
              { value: 'off', label: 'Off — manual trigger only' },
              { value: 'custom', label: 'Custom cadence…' },
            ]}
            value={choice}
            onValueChange={(v: string) => setChoice(v as ScheduleChoice)}
          />
          {choice === 'custom' && (
            <TextInput
              aria-label="Custom cadence"
              value={custom}
              onValueChange={setCustom}
              placeholder="every 6h, daily 03:00, cron 0 3 * * *"
              autoComplete="off"
            />
          )}
          <FormGroup.Help>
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
          </FormGroup.Help>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={busy || !connection}
            onClick={saveSchedule}
          >
            Save schedule
          </Button>
        </FormGroup>
        <FormGroup>
          <Label htmlFor="sp-default-since">Crawl documents modified since (default)</Label>
          <TextInput id="sp-default-since" type="date" value={since} onValueChange={setSince} />
          <FormGroup.Help>
            {stored.minModified
              ? `Currently: documents modified on/after ${stored.minModified} (default — applies to scopes without their own filter).`
              : 'Currently: no default filter — a scope without its own filter is crawled unfiltered.'}{' '}
            Widening this date later needs “List every folder again” on the next run.
          </FormGroup.Help>
          <span>
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={busy || !connection}
              onClick={() => saveFilter(false)}
            >
              Save
            </Button>{' '}
            <ButtonInline disabled={busy || !connection} onClick={() => saveFilter(true)}>
              Clear
            </ButtonInline>
          </span>
        </FormGroup>
      </SidePanelSection>

      <SidePanelSection
        title="Claim extraction policy"
        description={factsSaved ?? undefined}
        end={
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={busy || !connection}
            onClick={saveFacts}
          >
            Save
          </Button>
        }
      >
        <FormGroup>
          <Label>Retry</Label>
          <Select
            aria-label="Retry"
            items={RETRY_MODES}
            value={facts.retry_mode}
            onValueChange={(v: string) => setFacts({ ...facts, retry_mode: v })}
          />
        </FormGroup>
        <FormGroup>
          <Label>Transport</Label>
          <Select
            aria-label="Transport"
            items={TRANSPORTS}
            value={facts.transport}
            onValueChange={(v: string) => setFacts({ ...facts, transport: v })}
          />
        </FormGroup>
        <FormGroup>
          <Label>Provider</Label>
          <Select
            aria-label="Provider"
            items={PROVIDERS}
            value={facts.provider}
            onValueChange={(v: string) => setFacts({ ...facts, provider: v })}
          />
        </FormGroup>
        {facts.provider === 'vertex' && (
          <FormGroup>
            <Label htmlFor="sp-vertex-region">Vertex region</Label>
            <TextInput
              id="sp-vertex-region"
              value={facts.vertex_region}
              onValueChange={(v) => setFacts({ ...facts, vertex_region: v })}
              autoComplete="off"
            />
          </FormGroup>
        )}
      </SidePanelSection>

      <SidePanelSection
        title="Configuration"
        description="Read-only — the extraction block is deploy-time configuration."
      >
        <FactList
          layout="properties"
          label="Configuration tools"
          facts={[
            {
              label: 'Configuration',
              value: (
                <ButtonInline onClick={() => setDialog('config')}>View configuration</ButtonInline>
              ),
            },
            {
              label: 'Redaction',
              value: (
                <ButtonInline onClick={() => setDialog('redaction')}>
                  Preview redaction…
                </ButtonInline>
              ),
            },
            {
              label: 'Shards',
              value: (
                <ButtonInline onClick={() => setDialog('shards')}>Preview shards…</ButtonInline>
              ),
            },
          ]}
        />
      </SidePanelSection>

      {dialog === 'credential' && (
        <CredentialDialog
          client={client}
          connectionId={id}
          secret={cert?.auth_method === 'client_secret'}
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

function rawExtraction(connection: SourceConnection): unknown {
  const config = connection.config
  return config && typeof config === 'object'
    ? (config as Record<string, unknown>).extraction
    : null
}

function CredentialDialog({
  client,
  connectionId,
  secret,
  onClose,
  onSaved,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  secret: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const check = secret ? null : pemCheck(value)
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
            ? 'Server vault key missing — set AGNES_VAULT_KEY first.'
            : `Failed: ${message(e, 'unknown error')}`,
        ),
      )
      .finally(() => setBusy(false))
  }
  return (
    <DialogShell
      open
      title={secret ? 'Update client secret' : 'Update certificate'}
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
        <FormGroup.Help>Stored write-only in the server vault.</FormGroup.Help>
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
                ? 'This needs a Postgres backend — this instance records no extraction runs.'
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
                value: `≈ ${s.expected.toLocaleString()} documents · ${s.units} ${s.units === 1 ? 'unit' : 'units'}`,
              }))}
            />
            <p>{`Total expected documents across shards (≈, never exact): ${plan.total.toLocaleString()}`}</p>
            {plan.looseFiles.length > 0 && (
              <Note tone="neutral">
                {`${plan.looseFiles.length} ${plan.looseFiles.length === 1 ? 'document sits' : 'documents sit'} directly at a drive root — covered by the remainder shard at crawl time: ${plan.looseFiles.slice(0, 10).join(', ')}${plan.looseFiles.length > 10 ? ', …' : ''}`}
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
