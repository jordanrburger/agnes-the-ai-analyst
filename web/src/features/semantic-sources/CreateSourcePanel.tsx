import {
  Button,
  FormGroup,
  Label,
  PasswordInput,
  Select,
  TextInput,
  Textarea,
  type SelectItem,
} from '@keboola/design'
import { useState } from 'react'
import { SidePanel } from '../../patterns'
import type {
  CreateSemanticSourceRequest,
  SemanticSourceAdapter,
  SemanticSourceKind,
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

export interface CreateSourcePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  busy: boolean
  vaultToken?: boolean
  onSubmit: (body: CreateSemanticSourceRequest, token?: string) => void
  onValidationError: (message: string) => void
}

export function CreateSourcePanel({
  open,
  onOpenChange,
  busy,
  vaultToken = false,
  onSubmit,
  onValidationError,
}: CreateSourcePanelProps) {
  const [name, setName] = useState('')
  const [kind, setKind] = useState<SemanticSourceKind>('git')
  const [repoUrl, setRepoUrl] = useState('')
  const [ref, setRef] = useState('')
  const [glob, setGlob] = useState('')
  const [tokenEnv, setTokenEnv] = useState('')
  const [token, setToken] = useState('')
  const [document, setDocument] = useState('')
  const [adapter, setAdapter] = useState<SemanticSourceAdapter>('snowflake_semantic')

  const reset = () => {
    setName('')
    setKind('git')
    setRepoUrl('')
    setRef('')
    setGlob('')
    setTokenEnv('')
    setToken('')
    setDocument('')
    setAdapter('snowflake_semantic')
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

  const submit = () => {
    const trimmedName = name.trim()
    if (!trimmedName) {
      onValidationError('Name is required')
      return
    }
    if (kind === 'git') {
      const trimmedRepoUrl = repoUrl.trim()
      const trimmedGlob = glob.trim()
      if (!trimmedRepoUrl) {
        onValidationError('Repository URL is required for a git source')
        return
      }
      if (!trimmedGlob) {
        onValidationError('Glob is required for a git source')
        return
      }
      const config: Record<string, unknown> = { repo_url: trimmedRepoUrl, glob: trimmedGlob }
      const trimmedRef = ref.trim()
      if (trimmedRef) config.ref = trimmedRef
      const trimmedTokenEnv = tokenEnv.trim()
      if (trimmedTokenEnv) config.token_env = trimmedTokenEnv
      const trimmedToken = vaultToken ? token.trim() : ''
      onSubmit(
        { name: trimmedName, kind, adapter: 'native', config, enabled: true },
        trimmedToken || undefined,
      )
      return
    }
    if (kind === 'upload') {
      if (!document.trim()) {
        onValidationError('Paste a document for an upload source')
        return
      }
      onSubmit({
        name: trimmedName,
        kind,
        adapter: 'native',
        config: { documents: [document] },
        enabled: true,
      })
      return
    }
    onSubmit({ name: trimmedName, kind, adapter, config: {}, enabled: true })
  }

  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) reset()
        onOpenChange(next)
      }}
      title="Add semantic source"
      subtitle="Register where semantic-layer documents come from. After saving, use Sync on its row to import."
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
                placeholder="semantic/**/*.yaml"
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

        {kind === 'upload' && (
          <FormGroup>
            <Label htmlFor="new-document">Ossie document (YAML)</Label>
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
      </div>
    </SidePanel>
  )
}
