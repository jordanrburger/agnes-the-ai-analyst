import {
  Button,
  FileUpload,
  FormGroup,
  Label,
  PasswordInput,
  Select,
  TextInput,
  Textarea,
  type SelectItem,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { pluralize, SidePanel } from '../../patterns'
import { PreviewState } from './EditSourcePanel'
import { SyncIntervalField } from './ModelPicker'
import { EMPTY_SETTINGS, settingsBody } from './modelSelection'
import type {
  CreateSemanticSourceRequest,
  ModelSettings,
  SemanticPreviewRequest,
  SemanticSourceAdapter,
  SemanticSourceKind,
  SemanticSourcePreview,
} from './types'

const KIND_OPTIONS: SelectItem[] = [
  { value: 'git', label: 'git — clone a repo, read matching files' },
  { value: 'upload', label: 'upload — paste a document directly' },
  { value: 'connection', label: 'connection — pull from a data-source connection' },
]

const ADAPTER_OPTIONS: SelectItem[] = [
  {
    value: 'snowflake_semantic',
    label: 'snowflake_semantic — Snowflake semantic views (CREATE SEMANTIC VIEW)',
  },
  {
    value: 'databricks_metric_views',
    label: 'databricks_metric_views — Unity Catalog metric views',
  },
  { value: 'keboola_metastore', label: 'keboola_metastore — Keboola project Metastore' },
]

const FORMAT_OPTIONS: SelectItem[] = [
  { value: 'native', label: 'Ossie document (YAML)' },
  { value: 'powerbi_tmsl', label: 'Power BI model (model.bim, TMSL)' },
  { value: 'powerbi_tmdl', label: 'Power BI project (TMDL folder)' },
]

type DocumentFormat = 'native' | 'powerbi_tmsl' | 'powerbi_tmdl'

const GLOB_PLACEHOLDER: Record<DocumentFormat, string> = {
  native: 'semantic/**/*.yaml',
  powerbi_tmsl: '**/model.bim (default)',
  powerbi_tmdl: '**/*.tmdl (default)',
}

async function readTmdlFiles(files: File[]): Promise<Record<string, string>> {
  const out: Record<string, string> = {}
  for (const file of files) {
    const named = file as File & { path?: string; webkitRelativePath?: string }
    const path = named.path || named.webkitRelativePath || file.name
    if (path.toLowerCase().endsWith('.tmdl')) out[path] = await file.text()
  }
  return out
}

export interface CreateSourcePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  busy: boolean
  vaultToken?: boolean
  powerbiImport?: boolean
  onSubmit: (body: CreateSemanticSourceRequest, token?: string) => void
  onValidationError: (message: string) => void
  loadPreview: (body: SemanticPreviewRequest) => Promise<SemanticSourcePreview>
}

type Draft = { body: CreateSemanticSourceRequest; token?: string } | { error: string }

export function CreateSourcePanel({
  open,
  onOpenChange,
  busy,
  vaultToken = false,
  powerbiImport = false,
  onSubmit,
  onValidationError,
  loadPreview,
}: CreateSourcePanelProps) {
  const [name, setName] = useState('')
  const [kind, setKind] = useState<SemanticSourceKind>('git')
  const [repoUrl, setRepoUrl] = useState('')
  const [ref, setRef] = useState('')
  const [glob, setGlob] = useState('')
  const [tokenEnv, setTokenEnv] = useState('')
  const [token, setToken] = useState('')
  const [document, setDocument] = useState('')
  const [format, setFormat] = useState<DocumentFormat>('native')
  const [tmdlFiles, setTmdlFiles] = useState<Record<string, string>>({})
  const [adapter, setAdapter] = useState<SemanticSourceAdapter>('snowflake_semantic')
  const [settings, setSettings] = useState<ModelSettings>(EMPTY_SETTINGS)
  const [previewFor, setPreviewFor] = useState<SemanticPreviewRequest | null>(null)

  const reset = () => {
    setName('')
    setKind('git')
    setRepoUrl('')
    setRef('')
    setGlob('')
    setTokenEnv('')
    setToken('')
    setDocument('')
    setFormat('native')
    setTmdlFiles({})
    setAdapter('snowflake_semantic')
    setSettings(EMPTY_SETTINGS)
    setPreviewFor(null)
  }

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) reset()
  }

  const cancel = () => {
    reset()
    onOpenChange(false)
  }

  const draft = (): Draft => {
    const trimmedName = name.trim()
    if (kind === 'git') {
      const trimmedRepoUrl = repoUrl.trim()
      const trimmedGlob = glob.trim()
      if (!trimmedRepoUrl) return { error: 'Repository URL is required for a git source' }
      if (!trimmedGlob && format === 'native') return { error: 'Glob is required for a git source' }
      const config: Record<string, unknown> = { repo_url: trimmedRepoUrl }
      if (trimmedGlob) config.glob = trimmedGlob
      const trimmedRef = ref.trim()
      if (trimmedRef) config.ref = trimmedRef
      const trimmedTokenEnv = tokenEnv.trim()
      if (trimmedTokenEnv) config.token_env = trimmedTokenEnv
      const trimmedToken = vaultToken ? token.trim() : ''
      return {
        body: { name: trimmedName, kind, adapter: format, config, enabled: true },
        token: trimmedToken || undefined,
      }
    }
    if (kind === 'upload') {
      if (format === 'powerbi_tmdl') {
        if (Object.keys(tmdlFiles).length === 0)
          return { error: 'Choose a Power BI project folder that contains .tmdl files' }
        return {
          body: {
            name: trimmedName,
            kind,
            adapter: format,
            config: { files: tmdlFiles },
            enabled: true,
          },
        }
      }
      if (!document.trim()) return { error: 'Paste a document for an upload source' }
      return {
        body: {
          name: trimmedName,
          kind,
          adapter: format,
          config: { documents: [document] },
          enabled: true,
        },
      }
    }
    return { body: { name: trimmedName, kind, adapter, config: {}, enabled: true } }
  }

  const previewRequest = (d: Draft): SemanticPreviewRequest | null =>
    'error' in d ? null : { kind: d.body.kind, adapter: d.body.adapter, config: d.body.config }

  const preview = useQuery({
    queryKey: ['semantic-source-preview', 'new', previewFor],
    queryFn: () => loadPreview(previewFor as SemanticPreviewRequest),
    enabled: previewFor !== null,
    retry: false,
  })

  const current = previewRequest(draft())
  const stale = previewFor !== null && JSON.stringify(current) !== JSON.stringify(previewFor)

  const startPreview = () => {
    const d = draft()
    if ('error' in d) {
      onValidationError(d.error)
      return
    }
    setPreviewFor(previewRequest(d))
  }

  const submit = () => {
    if (!name.trim()) {
      onValidationError('Name is required')
      return
    }
    const d = draft()
    if ('error' in d) {
      onValidationError(d.error)
      return
    }
    onSubmit({ ...d.body, ...settingsBody(settings, null) }, d.token)
  }

  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) reset()
        onOpenChange(next)
      }}
      title="Add semantic source"
      subtitle="Register where semantic-layer documents come from. Preview its models to choose what it syncs. After saving, use Sync now on its row to import."
      size="wide"
      footer={
        <>
          <Button type="button" variant="invisible" onClick={cancel} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" variant="primary" onClick={submit} disabled={busy}>
            {busy ? 'Adding…' : 'Add source'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <FormGroup>
          <Label htmlFor="new-name">Name</Label>
          <TextInput
            id="new-name"
            value={name}
            onValueChange={setName}
            placeholder="e.g. Finance models"
            autoComplete="off"
          />
        </FormGroup>

        <FormGroup>
          <Label htmlFor="new-kind">Kind</Label>
          <Select
            id="new-kind"
            items={KIND_OPTIONS}
            value={kind}
            onValueChange={(value) => setKind(value as SemanticSourceKind)}
          />
        </FormGroup>

        {(kind === 'git' || kind === 'upload') && (
          <FormGroup>
            <Label htmlFor="new-format">Format</Label>
            <Select
              id="new-format"
              items={powerbiImport ? FORMAT_OPTIONS : FORMAT_OPTIONS.slice(0, 1)}
              value={format}
              onValueChange={(value) => setFormat(value as DocumentFormat)}
            />
            {powerbiImport && format !== 'native' && (
              <FormGroup.Help>
                A Power BI model is imported as a semantic model; a DAX measure is shown as a
                definition and is never run.
              </FormGroup.Help>
            )}
          </FormGroup>
        )}

        {kind === 'git' && (
          <>
            <FormGroup>
              <Label htmlFor="new-repo-url">Repository URL</Label>
              <TextInput
                id="new-repo-url"
                value={repoUrl}
                onValueChange={setRepoUrl}
                placeholder="https://example.com/semantics.git"
                autoComplete="off"
              />
            </FormGroup>
            <FormGroup>
              <Label htmlFor="new-ref">
                Ref <span>(default: main)</span>
              </Label>
              <TextInput
                id="new-ref"
                value={ref}
                onValueChange={setRef}
                placeholder="main"
                autoComplete="off"
              />
            </FormGroup>
            <FormGroup>
              <Label htmlFor="new-glob">Glob</Label>
              <TextInput
                id="new-glob"
                value={glob}
                onValueChange={setGlob}
                placeholder={GLOB_PLACEHOLDER[format]}
                autoComplete="off"
              />
            </FormGroup>
            {vaultToken && (
              <FormGroup>
                <Label htmlFor="new-token">
                  Access token <span>(optional, private repos)</span>
                </Label>
                <PasswordInput
                  id="new-token"
                  autoComplete="new-password"
                  value={token}
                  onValueChange={setToken}
                  placeholder="Paste the token"
                />
                <FormGroup.Help>Stored encrypted and never shown again.</FormGroup.Help>
              </FormGroup>
            )}
            <FormGroup>
              <Label htmlFor="new-token-env">
                Token environment variable{' '}
                <span>
                  {vaultToken
                    ? '(advanced, used when no token is stored)'
                    : '(optional, private repos)'}
                </span>
              </Label>
              <TextInput
                id="new-token-env"
                value={tokenEnv}
                onValueChange={setTokenEnv}
                placeholder="e.g. FINANCE_GIT_TOKEN"
                autoComplete="off"
              />
            </FormGroup>
          </>
        )}

        {kind === 'upload' && format === 'powerbi_tmdl' && (
          <FormGroup>
            <Label htmlFor="new-tmdl-folder">Power BI project folder</Label>
            <FileUpload
              accept={{ 'text/plain': ['.tmdl'] }}
              maxFiles={5000}
              onFilesChange={(files) => {
                void readTmdlFiles(files).then(setTmdlFiles)
              }}
            >
              <FileUpload.DropZone inputId="new-tmdl-folder" />
            </FileUpload>
            <FormGroup.Help>
              {pluralize(Object.keys(tmdlFiles).length, '.tmdl file')} read. Drop the project folder
              that holds the .SemanticModel folders.
            </FormGroup.Help>
          </FormGroup>
        )}

        {kind === 'upload' && format !== 'powerbi_tmdl' && (
          <FormGroup>
            <Label htmlFor="new-document">
              {format === 'powerbi_tmsl' ? 'Power BI model (model.bim)' : 'Ossie document (YAML)'}
            </Label>
            <Textarea
              id="new-document"
              value={document}
              onValueChange={setDocument}
              autoComplete="off"
              placeholder={
                'version: "0.2.0.dev0"\nsemantic_model:\n  - name: retail\n    datasets: [...]'
              }
            />
          </FormGroup>
        )}

        {kind === 'connection' && (
          <FormGroup>
            <Label htmlFor="new-adapter">Adapter</Label>
            <Select
              id="new-adapter"
              items={ADAPTER_OPTIONS}
              value={adapter}
              onValueChange={(value) => setAdapter(value as SemanticSourceAdapter)}
            />
            <FormGroup.Help>
              Reads the instance&apos;s already-configured connection for that source type — no
              separate credentials here.
            </FormGroup.Help>
          </FormGroup>
        )}

        <SyncIntervalField
          id="new-interval"
          value={settings.sync_interval_hours}
          disabled={busy}
          onChange={(hours) => setSettings({ ...settings, sync_interval_hours: hours })}
        />

        <div className="tw:flex tw:flex-col tw:gap-2">
          <div>
            <Button type="button" variant="secondary" onClick={startPreview} disabled={busy}>
              {previewFor === null ? 'Preview models' : 'Preview again'}
            </Button>
          </div>
          {previewFor === null ? (
            <FormGroup.Help>
              Reads the models this source would import, without importing anything, so you can pick
              which ones it syncs and what it leaves out.
            </FormGroup.Help>
          ) : (
            <>
              {stale && (
                <FormGroup.Help>
                  The source settings changed since this preview. Preview again to see their models.
                </FormGroup.Help>
              )}
              <PreviewState
                query={preview}
                settings={settings}
                disabled={busy}
                onChange={setSettings}
              />
            </>
          )}
        </div>
      </div>
    </SidePanel>
  )
}
