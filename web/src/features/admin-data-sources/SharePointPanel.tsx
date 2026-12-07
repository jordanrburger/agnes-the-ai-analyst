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
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  AppLink,
  EditableRows,
  formatNumber,
  ResourceChip,
  type EditableColumn,
  Note,
  type NoteItem,
  PanelSteps,
  SidePanelSection,
  LoadFailed,
  StateView,
  type PanelStep,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { TreePicker, type TreeNode, type TreePick } from '../../patterns/TreePicker'
import { GroupPicker } from '../linked-apps/GroupPicker'
import type { AdminDataSourcesClient } from './api'
import {
  EMPTY_SP_FORM,
  spCredentials,
  SP_SEARCH_MODES,
  checkSpCertificateOnly,
  SP_IDS_HALF,
  SP_IDS_REQUIRED,
  SP_NAME_MISSING,
  SP_NAME_TAKEN,
  checkSpForm,
  spGeneratesOnly,
  connectSharePoint,
  crawlFilterText,
  loadSpLevel,
  manualSitesOf,
  parentScopeProposalOn,
  parentScopeProposals,
  PEM_ACCEPT,
  checkSpIdentity,
  completeSpIdentity,
  hasSpIdentity,
  pemCheck,
  anonymizationText,
  scopeBody,
  searchMatches,
  searchNotice,
  storeSpCredential,
  treeErrorText,
  type SpCredential,
  type SpForm,
  type SpGeneratedCertificate,
  type ParentScopeProposal,
  type SpLevel,
  type SpSearchMode,
} from './sharepoint'
import { ConnectionSaveError } from './snowflake'
import { CertificateLine, CertificateNote, saveCertificate } from './SpCertificate'
import { DocumentPreparationHelp } from './DocumentSourceFields'
import {
  LEGACY_GPU_PREPARATION,
  PREPARATION_PROFILES,
  configuredPreparationProfile,
  preparationProfile,
} from './documentSources'
import type { SpScope, SpScopeBody, SpTreeItem } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export type SharePointEntry =
  | { kind: 'new'; continueId?: string }
  | { kind: 'scope' | 'share'; connectionId: string }

export interface SharePointPanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: AdminDataSourcesClient
  entry: SharePointEntry
  documentPreparation?: boolean
}

const NEW_CONNECTION = '__new__'
const FIX_NAME = 'Fix the connection name above.'
const FIX_IDS = 'Fix the tenant and client ID above.'
const FIELD_SUMMARIES = [FIX_NAME, FIX_IDS]
const NO_SERVER_CERTIFICATE: string[] = []

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

function IdentityFields({
  form,
  set,
  optional = false,
  error = null,
}: {
  form: SpForm
  set: (key: 'tenantId' | 'clientId') => (value: string) => void
  optional?: boolean
  error?: string | null
}) {
  return (
    <>
      <FormGroup state={error && !form.tenantId.trim() ? 'error' : 'default'}>
        <Label htmlFor="sp-tenant">{optional ? 'Tenant ID (optional)' : 'Tenant ID'}</Label>
        <TextInput
          id="sp-tenant"
          value={form.tenantId}
          onValueChange={set('tenantId')}
          placeholder="11111111-1111-1111-1111-111111111111"
          autoComplete="off"
          spellCheck={false}
          required={!optional}
        />
        <FormGroup.Help>
          {optional
            ? "The Entra tenant this app registration belongs to. Leave both IDs empty if the client's IT has not created the app registration yet."
            : 'The Entra tenant this app registration belongs to.'}
        </FormGroup.Help>
      </FormGroup>
      <FormGroup state={error && !form.clientId.trim() ? 'error' : 'default'}>
        <Label htmlFor="sp-client">
          {optional ? 'Client (application) ID (optional)' : 'Client (application) ID'}
        </Label>
        <TextInput
          id="sp-client"
          value={form.clientId}
          onValueChange={set('clientId')}
          placeholder="App registration client ID"
          autoComplete="off"
          spellCheck={false}
          required={!optional}
        />
        {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
      </FormGroup>
    </>
  )
}

function ConnectBody({
  form,
  onForm,
  nameError,
  identityError,
  existing,
  needsIdentity,
  chosen,
  onChosen,
  serverCertificateEnvs,
  serverCredentialsFailed,
  onRetryServerCredentials,
}: {
  form: SpForm
  onForm: (form: SpForm) => void
  nameError: string | null
  identityError: string | null
  existing: { id: string; name: string }[]
  needsIdentity: boolean
  chosen: string
  onChosen: (id: string) => void
  serverCertificateEnvs: string[]
  serverCredentialsFailed: boolean
  onRetryServerCredentials: () => void
}) {
  const set =
    (key: 'name' | 'tenantId' | 'clientId' | 'pem' | 'envName' | 'secret') => (value: string) =>
      onForm({ ...form, [key]: value })
  const check = form.credential === 'upload' ? pemCheck(form.pem) : null
  return (
    <>
      {existing.length > 0 && (
        <FormGroup>
          <Label htmlFor="sp-existing">Continue an existing connection</Label>
          <Select
            id="sp-existing"
            items={[
              { value: NEW_CONNECTION, label: 'Connect a new tenant' },
              ...existing.map((c) => ({ value: c.id, label: c.name })),
            ]}
            value={chosen}
            onValueChange={(value) => value && onChosen(String(value))}
          />
        </FormGroup>
      )}
      {needsIdentity && (
        <>
          <Note tone="neutral">
            This connection has no tenant ID or client ID yet. Enter them to continue; the stored
            credential is kept.
          </Note>
          <IdentityFields form={form} set={set} error={identityError} />
        </>
      )}
      {chosen === NEW_CONNECTION && (
        <>
          <FormGroup state={nameError ? 'error' : 'default'}>
            <Label htmlFor="sp-name">Connection name</Label>
            <TextInput
              id="sp-name"
              value={form.name}
              onValueChange={set('name')}
              placeholder="e.g. Corp SharePoint"
              autoComplete="off"
            />
            {nameError ? (
              <FormGroup.Error role="alert">{nameError}</FormGroup.Error>
            ) : (
              <FormGroup.Help>
                {form.credential === 'generate'
                  ? 'So you can tell connections apart, and find this one again when IT sends back the IDs.'
                  : 'So you can tell connections apart.'}
              </FormGroup.Help>
            )}
          </FormGroup>
          <IdentityFields
            form={form}
            set={set}
            optional={form.credential === 'generate'}
            error={identityError}
          />
          <FormGroup>
            <Label htmlFor="sp-credential">Credential</Label>
            <Select
              id="sp-credential"
              items={spCredentials(serverCertificateEnvs.length > 0).map((c) => ({
                value: c.value,
                label: c.label,
              }))}
              value={form.credential}
              onValueChange={(value) =>
                value &&
                onForm({
                  ...form,
                  credential: value as SpCredential,
                  envName:
                    value === 'env' && !serverCertificateEnvs.includes(form.envName.trim())
                      ? (serverCertificateEnvs[0] ?? '')
                      : form.envName,
                })
              }
            />
            {form.credential === 'generate' && (
              <FormGroup.Help>
                The server creates the key pair and keeps the private key in its vault. You download
                only the public certificate (.cer) for the client&apos;s IT. No IDs yet? Leave them
                empty: Generate certificate makes it now and you connect later.
              </FormGroup.Help>
            )}
          </FormGroup>
          {serverCredentialsFailed && (
            <Note tone="warn" actions={[{ label: 'Try again', onClick: onRetryServerCredentials }]}>
              Could not check whether the server provides a certificate, so Server certificate is
              not listed.
            </Note>
          )}
          {form.credential === 'upload' && (
            <>
              <FormGroup>
                <Label htmlFor="sp-pem">Certificate and private key (PEM)</Label>
                <Textarea
                  id="sp-pem"
                  value={form.pem}
                  onValueChange={set('pem')}
                  minRows={5}
                  maxRows={10}
                  placeholder="-----BEGIN CERTIFICATE----- … -----BEGIN PRIVATE KEY-----"
                  spellCheck={false}
                />
                <FormGroup.Help>
                  Paste the certificate followed by its private key, or upload the files. Stored
                  write-only in the server vault.
                </FormGroup.Help>
              </FormGroup>
              <FileUpload
                accept={PEM_ACCEPT}
                multiple
                onFilesChange={(files) =>
                  void Promise.all(files.map((f) => f.text())).then((texts) =>
                    onForm({ ...form, pem: texts.join('\n') }),
                  )
                }
              >
                <FileUpload.DropZone inputId="sp-pem-file" />
              </FileUpload>
              {check && <Note tone={check.ok ? 'neutral' : 'warn'}>{check.text}</Note>}
            </>
          )}
          {form.credential === 'env' && (
            <FormGroup>
              <Label htmlFor="sp-env">Environment variable</Label>
              <Select
                id="sp-env"
                items={serverCertificateEnvs.map((name) => ({ value: name, label: name }))}
                value={form.envName}
                onValueChange={(value) => value && onForm({ ...form, envName: String(value) })}
              />
              <FormGroup.Help>
                The server variables that hold a usable certificate. The server reads the
                certificate from the one you pick.
              </FormGroup.Help>
            </FormGroup>
          )}
          {form.credential === 'secret' && (
            <FormGroup>
              <Label htmlFor="sp-secret">Client secret</Label>
              <TextInput
                id="sp-secret"
                type="password"
                value={form.secret}
                onValueChange={set('secret')}
                autoComplete="off"
              />
              <FormGroup.Help>
                Stored write-only in the server vault. Client secrets expire: renew it here before
                it does, or crawls stop.
              </FormGroup.Help>
            </FormGroup>
          )}
        </>
      )}
    </>
  )
}

const ANONYMIZE_COLUMNS: EditableColumn[] = [
  { id: 'anonymize', kind: 'toggle', header: 'Anonymize' },
]

const PREPARATION_COLUMNS: EditableColumn[] = [
  ...ANONYMIZE_COLUMNS,
  {
    id: 'preparation_profile',
    kind: 'select',
    header: 'Document preparation',
    options: PREPARATION_PROFILES,
  },
]

type ScopeSettingsPatch = Pick<Partial<SpScopeBody>, 'anonymize' | 'preparation_profile'>

function CollectionChip({ scope }: { scope: SpScope }) {
  return scope.collection ? (
    <ResourceChip kind="collection" name={scope.collection.name} size="sm" />
  ) : null
}

function ScopeRows({
  scopes,
  busy,
  documentPreparation,
  onSettings,
}: {
  scopes: readonly SpScope[]
  busy: boolean
  documentPreparation: boolean
  onSettings: (scope: SpScope, patch: ScopeSettingsPatch) => void
}) {
  if (scopes.length === 0) return null
  const hasLegacyProfile =
    documentPreparation &&
    scopes.some((scope) => scope.preparation_profile === LEGACY_GPU_PREPARATION)
  return (
    <SidePanelSection
      title="Confirmed scopes"
      description="Each confirmed site, library or folder is indexed into its own collection."
    >
      {documentPreparation && (
        <Note tone="neutral">
          <DocumentPreparationHelp sharePoint />
          {hasLegacyProfile && ' The saved GPU setting maps to Docling on CPU.'}
        </Note>
      )}
      <EditableRows<SpScope>
        label="Confirmed scopes"
        rows={scopes}
        rowKey={(s) => s.source_scope_id ?? s.display_path ?? ''}
        rowLabel={(s) => s.display_path ?? s.source_scope_id ?? 'scope'}
        describe={{
          header: 'Scope',
          cell: (s) => (
            <>
              {s.display_path ?? s.source_scope_id} <CollectionChip scope={s} />
              {documentPreparation && s.preparation_profile === LEGACY_GPU_PREPARATION && (
                <span className="tw:block tw:text-sm tw:text-muted-foreground">
                  Saved GPU setting
                </span>
              )}
            </>
          ),
        }}
        columns={documentPreparation ? PREPARATION_COLUMNS : ANONYMIZE_COLUMNS}
        initial={(s) => ({
          anonymize: s.anonymize ? 'true' : 'false',
          preparation_profile: preparationProfile(s.preparation_profile).value,
        })}
        disabled={busy}
        rowActions={{
          quick: (scope) =>
            documentPreparation && scope.preparation_profile === LEGACY_GPU_PREPARATION ? (
              <ButtonInline
                disabled={busy}
                aria-label={`Save ${scope.display_path ?? scope.source_scope_id ?? 'scope'} as Docling on CPU`}
                onClick={() => onSettings(scope, { preparation_profile: 'docling-cpu' })}
              >
                Save as Docling on CPU
              </ButtonInline>
            ) : null,
        }}
        onChange={(entries) => {
          for (const { row, values } of entries) {
            const on = values.anonymize === 'true'
            const patch: ScopeSettingsPatch = {}
            if (on !== row.anonymize) patch.anonymize = on
            const profile = configuredPreparationProfile(values.preparation_profile)
            if (
              documentPreparation &&
              profile &&
              profile.value !== preparationProfile(row.preparation_profile).value
            )
              patch.preparation_profile = profile.value
            if (Object.keys(patch).length) onSettings(row, patch)
          }
        }}
      />
    </SidePanelSection>
  )
}

export function SharePointPanel({
  open,
  onOpenChange,
  client,
  entry,
  documentPreparation = false,
}: SharePointPanelProps) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState<SpForm>(EMPTY_SP_FORM)
  const [chosen, setChosen] = useState(NEW_CONNECTION)
  const [connectionId, setConnectionId] = useState<string | null>(null)
  const [credentialPending, setCredentialPending] = useState(false)
  const [pendingCredential, setPendingCredential] = useState<SpCredential | null>(null)
  const [createdId, setCreatedId] = useState<string | null>(null)
  const [certificate, setCertificate] = useState<SpGeneratedCertificate | null>(null)
  const [nameError, setNameError] = useState<string | null>(null)
  const [identityError, setIdentityError] = useState<string | null>(null)
  const writes = useRef<Promise<unknown>>(Promise.resolve())
  const drives = useRef(new Map<string, string>())
  const [siteUrl, setSiteUrl] = useState('')
  const [siteError, setSiteError] = useState<string | null>(null)
  const [scopeNote, setScopeNote] = useState<ReactNode>(null)
  const [scopeBusy, setScopeBusy] = useState(false)
  const [treeVersion, setTreeVersion] = useState(0)
  const [chosenGroups, setChosenGroups] = useState<Record<string, Set<string>>>({})
  const [dates, setDates] = useState<Record<string, string>>({})
  const [relist, setRelist] = useState(false)
  const [shared, setShared] = useState<number | null>(null)
  const [uniqueSeen, setUniqueSeen] = useState<ReadonlySet<string>>(new Set())
  const [levels, setLevels] = useState<ReadonlyMap<string, SpLevel>>(new Map())
  const [notNow, setNotNow] = useState<ReadonlySet<string>>(new Set())

  const [wasOpen, setWasOpen] = useState(false)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setForm(EMPTY_SP_FORM)
      setChosen(entry.kind === 'new' && entry.continueId ? entry.continueId : NEW_CONNECTION)
      setConnectionId(entry.kind === 'new' ? null : entry.connectionId)
      setCredentialPending(false)
      setPendingCredential(null)
      setCreatedId(null)
      setCertificate(null)
      setNameError(null)
      setIdentityError(null)
      drives.current = new Map()
      setSiteUrl('')
      setSiteError(null)
      setScopeNote(null)
      setScopeBusy(false)
      setTreeVersion((v) => v + 1)
      setChosenGroups({})
      setDates({})
      setShared(null)
      setUniqueSeen(new Set())
      setLevels(new Map())
      setNotNow(new Set())
    }
  }

  const connections = useQuery({
    queryKey: ['admin-data-sources', 'sharepoint-connections'],
    queryFn: () => client.connections('sharepoint'),
    enabled: open,
  })
  const serverCredentials = useQuery({
    queryKey: ['admin-data-sources', 'sharepoint-server-credentials'],
    queryFn: client.spServerCredentials,
    enabled: open,
    refetchOnWindowFocus: false,
  })
  const serverCredentialsSettled =
    serverCredentials.isSuccess && serverCredentials.fetchStatus === 'idle'
  const serverCertificateEnvs = serverCredentialsSettled
    ? serverCredentials.data.certificateEnvs
    : NO_SERVER_CERTIFICATE
  const envUnavailable =
    form.credential === 'env' && !serverCertificateEnvs.includes(form.envName.trim())
  useEffect(() => {
    if (serverCredentialsSettled && envUnavailable)
      setForm((f) => ({ ...f, credential: 'upload', envName: '' }))
  }, [serverCredentialsSettled, envUnavailable])
  const existing = (connections.data ?? []).map((c) => ({ id: c.id, name: c.name }))
  const picked = connections.data?.find((c) => c.id === chosen)
  const needsIdentity = picked !== undefined && !hasSpIdentity(picked)
  const row = connections.data?.find((c) => c.id === connectionId)

  const scopesKey = ['admin-data-sources', 'sp-scopes', connectionId] as const
  const scopes = useQuery({
    queryKey: scopesKey,
    queryFn: () => client.spScopes(connectionId ?? ''),
    enabled: open && connectionId !== null,
  })
  const scopeList = scopes.data?.items ?? []
  const groups = useQuery({
    queryKey: ['admin-data-sources', 'groups'],
    queryFn: client.groups,
    enabled: open && connectionId !== null,
  })

  const refreshScopes = () => queryClient.invalidateQueries({ queryKey: scopesKey })

  const connect = async (): Promise<string | null> => {
    if (chosen !== NEW_CONNECTION) {
      if (needsIdentity) {
        const invalid = checkSpIdentity(form)
        if (invalid) return atField(invalid)
        try {
          await completeSpIdentity(client, chosen, form)
        } catch (error) {
          return detailOf(error)
        } finally {
          void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
        }
      }
      setConnectionId(chosen)
      return null
    }
    if (createdId && !credentialPending) {
      setConnectionId(createdId)
      return null
    }
    return saveNew(checkSpForm(form), setConnectionId)
  }

  const generateOnly = async (): Promise<string | null> => {
    if (createdId && !credentialPending) return null
    return saveNew(checkSpCertificateOnly(form), () => undefined)
  }

  const atField = (message: string | null): string | null => {
    if (message === SP_IDS_REQUIRED || message === SP_IDS_HALF) {
      setIdentityError(
        message === SP_IDS_REQUIRED && form.credential === 'generate'
          ? 'Fill in both IDs, or leave both empty to generate the certificate now and connect later.'
          : message,
      )
      document.getElementById(form.tenantId.trim() ? 'sp-client' : 'sp-tenant')?.focus()
      return FIX_IDS
    }
    if (message !== SP_NAME_MISSING && message !== SP_NAME_TAKEN) return message
    setNameError(message)
    document.getElementById('sp-name')?.focus()
    return FIX_NAME
  }

  const saveNew = async (
    invalid: string | null,
    onSaved: (id: string) => void,
  ): Promise<string | null> => {
    if (createdId && pendingCredential && form.credential !== pendingCredential)
      return 'This connection already exists with a different credential. Use that credential again, or delete the connection under Data sources and connect again.'
    if (form.credential === 'env' && (!serverCredentialsSettled || envUnavailable))
      return 'The server certificate is not available right now. Pick it again or use another credential.'
    if (invalid) return atField(invalid)
    setNameError(null)
    setIdentityError(null)
    try {
      const saved = createdId
        ? { id: createdId, certificate: await storeSpCredential(client, createdId, form) }
        : await connectSharePoint(client, form)
      if (saved.certificate) {
        setCertificate(saved.certificate)
        saveCertificate(saved.certificate.filename, saved.certificate.certificate_pem, false)
      }
      setCreatedId(saved.id)
      onSaved(saved.id)
      setCredentialPending(false)
    } catch (error) {
      if (error instanceof ConnectionSaveError) {
        if (error.connectionId) {
          setCreatedId(error.connectionId)
          setCredentialPending(true)
          setPendingCredential(form.credential)
        }
        return atField(error.message)
      }
      return detailOf(error)
    } finally {
      void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    }
    return null
  }

  const extraSites: SpTreeItem[] = [
    ...manualSitesOf(row),
    ...scopeList
      .filter((s) => (s.source_scope_id ?? '').includes(','))
      .map((s) => ({
        id: s.source_scope_id ?? '',
        name: s.display_path ?? s.source_scope_id ?? '',
      })),
  ].filter((site, index, all) => all.findIndex((other) => other.id === site.id) === index)

  const serially = <T,>(work: () => Promise<T>): Promise<T> => {
    const next = writes.current.then(work, work)
    writes.current = next.catch(() => undefined)
    return next
  }
  const manualIds = new Set(manualSitesOf(row).map((s) => s.id))

  const load = async (trail: readonly TreeNode[]) => {
    if (!connectionId) return []
    try {
      const nodes = await loadSpLevel(client, connectionId, trail, extraSites)
      const drive = trail[1]
      if (drive) for (const node of nodes) drives.current.set(node.id, drive.id)
      const unique = nodes.filter(
        (n) => typeof n.meta === 'string' && n.meta.includes('Unique permissions'),
      )
      if (unique.length > 0) setUniqueSeen((seen) => new Set([...seen, ...unique.map((n) => n.id)]))
      const parent = trail[trail.length - 1]
      if (parent && drive)
        setLevels((seen) =>
          new Map(seen).set(parent.id, { trail, folders: nodes.filter((n) => n.selectable) }),
        )
      return nodes
    } catch (error) {
      throw new Error(treeErrorText(error), { cause: error })
    }
  }

  const scopeIds = new Set(scopeList.map((s) => s.source_scope_id ?? ''))

  const toggle = async (pick: TreePick, on: boolean) => {
    if (!connectionId) return
    const id = pick.node.id
    setScopeNote(null)
    try {
      if (on) {
        const driveId = pick.trail[1]?.id ?? drives.current.get(id)
        await serially(() =>
          client.spConfirmScope(
            connectionId,
            scopeBody(id, pick.path, undefined, driveId ? { drive_id: driveId } : {}),
          ),
        )
      } else {
        const removed = await serially(() => client.spRemoveScope(connectionId, id))
        if (removed.collection_kept && removed.collection)
          setScopeNote(
            <Note tone="neutral">
              {`The collection “${removed.collection.name}” still holds documents, so it was kept. Delete it from the `}
              <AppLink href="/library">Library</AppLink> if nobody needs it.
            </Note>,
          )
      }
    } catch (error) {
      throw new Error(
        `${on ? 'Could not confirm that scope' : 'Could not remove that scope'}: ${detailOf(error)}`,
        { cause: error },
      )
    } finally {
      await refreshScopes()
    }
  }

  const parentProfile = (proposal: ParentScopeProposal) => {
    const profiles = new Set(
      proposal.picked.map(
        (pick) =>
          preparationProfile(
            scopeList.find((scope) => scope.source_scope_id === pick.node.id)?.preparation_profile,
          ).value,
      ),
    )
    return profiles.size === 1 ? [...profiles][0] : undefined
  }
  const proposals =
    parentScopeProposalOn() && !scopeBusy
      ? parentScopeProposals(levels, scopeIds).filter(
          (p) => !notNow.has(p.parent.node.id) && parentProfile(p),
        )
      : []

  const swapToParent = async (proposal: ParentScopeProposal) => {
    if (!connectionId) return
    const name = proposal.parent.node.name
    setScopeBusy(true)
    const profile = parentProfile(proposal)
    const parentId = proposal.parent.node.id
    const driveId = proposal.parent.trail[1]?.id ?? drives.current.get(parentId)
    const anonymize = proposal.picked.some(
      (pick) => scopeList.find((s) => s.source_scope_id === pick.node.id)?.anonymize === true,
    )
    setScopeNote(null)
    try {
      await serially(() =>
        client.spConfirmScope(
          connectionId,
          scopeBody(parentId, proposal.parent.path, undefined, {
            anonymize,
            ...(profile && profile !== 'default' ? { preparation_profile: profile } : {}),
            ...(driveId ? { drive_id: driveId } : {}),
          }),
        ),
      )
    } catch (error) {
      setScopeNote(
        <Note tone="danger">{`Could not confirm ${name}, so nothing changed: ${detailOf(error)}`}</Note>,
      )
      setScopeBusy(false)
      return
    }
    const kept: string[] = []
    const left: string[] = []
    for (const pick of proposal.picked) {
      try {
        const removed = await serially(() => client.spRemoveScope(connectionId, pick.node.id))
        if (removed.collection_kept && removed.collection) kept.push(removed.collection.name)
      } catch {
        left.push(pick.node.name)
      }
    }
    await refreshScopes()
    setScopeBusy(false)
    const items: NoteItem[] = []
    if (left.length > 0)
      items.push({
        id: 'swap-left',
        tone: 'danger',
        title: `${name} is now a scope, but ${pluralize(left.length, 'subfolder scope')} could not be removed`,
        detail: `Untick ${left.join(', ')} in the tree below, or they are crawled twice.`,
      })
    if (kept.length > 0)
      items.push({
        id: 'swap-kept',
        tone: 'neutral',
        title: `${pluralize(kept.length, 'collection')} still ${pluralWord(kept.length, 'holds', 'hold')} documents, so ${pluralWord(kept.length, 'it was', 'they were')} kept`,
        detail: (
          <>
            {`${kept.join(', ')}. Delete ${pluralWord(kept.length, 'it', 'them')} from the `}
            <AppLink href="/library">Library</AppLink> if nobody needs{' '}
            {pluralWord(kept.length, 'it', 'them')}.
          </>
        ),
      })
    setScopeNote(items.length > 0 ? <Note items={items} /> : null)
    if (left.length === 0) toast.success(`${name} is now the scope, in place of its subfolders.`)
  }

  const proposalItems: NoteItem[] = proposals.map((proposal) => {
    const name = proposal.parent.node.name
    return {
      id: `parent-${proposal.parent.node.id}`,
      tone: 'neutral' as const,
      title: `Pick ${name} instead?`,
      detail: `${formatNumber(proposal.picked.length)} of the ${pluralize(proposal.folders, 'folder')} in ${name} are scopes. A scope on ${name} covers all of them and folders created later. Keep the separate scopes only if they need different groups.`,
      action: { label: `Use ${name} instead`, onClick: () => void swapToParent(proposal) },
      onDismiss: () => setNotNow((seen) => new Set([...seen, proposal.parent.node.id])),
      dismissLabel: 'Not now',
    }
  })

  const updateScopeSettings = async (scope: SpScope, patch: ScopeSettingsPatch) => {
    if (!connectionId || !scope.source_scope_id) return
    setScopeNote(null)
    setScopeBusy(true)
    try {
      const id = scope.source_scope_id
      await serially(() =>
        client.spConfirmScope(connectionId, scopeBody(id, scope.display_path ?? '', scope, patch)),
      )
      if (
        patch.preparation_profile &&
        patch.preparation_profile !== preparationProfile(scope.preparation_profile).value
      ) {
        setScopeNote(
          <Note tone="neutral" role="status">
            All documents in {scope.display_path || 'this scope'} will be prepared again on the next
            scheduled crawl.
          </Note>,
        )
      }
    } catch (error) {
      setScopeNote(<Note tone="danger">{`Could not confirm that scope: ${detailOf(error)}`}</Note>)
    } finally {
      setScopeBusy(false)
      await refreshScopes()
    }
  }

  const addSite = async () => {
    if (!connectionId || !siteUrl.trim()) {
      setSiteError('Paste the site URL first.')
      return
    }
    setSiteError(null)
    try {
      await client.spAddSite(connectionId, siteUrl.trim())
      setSiteUrl('')
      await queryClient.invalidateQueries({
        queryKey: ['admin-data-sources', 'sharepoint-connections'],
      })
      setTreeVersion((v) => v + 1)
    } catch (error) {
      setSiteError(`Could not add the site: ${detailOf(error)}`)
    }
  }

  const forgetSite = async (siteId: string) => {
    if (!connectionId) return
    try {
      await client.spRemoveSite(connectionId, siteId)
      await queryClient.invalidateQueries({
        queryKey: ['admin-data-sources', 'sharepoint-connections'],
      })
      setTreeVersion((v) => v + 1)
    } catch (error) {
      setSiteError(`Could not forget that site: ${detailOf(error)}`)
    }
  }

  const rowExtra = (pick: TreePick, checked: boolean): ReactNode => {
    const id = pick.node.id
    if (pick.trail.length > 0 || checked || !manualIds.has(id)) return null
    return (
      <Button type="button" variant="secondary" size="small" onClick={() => void forgetSite(id)}>
        Forget site
      </Button>
    )
  }

  const unique = scopeList.filter(
    (s) => s.access_mode !== 'mirrored' && uniqueSeen.has(s.source_scope_id ?? ''),
  )

  const groupsFor = (scope: SpScope) =>
    chosenGroups[scope.source_scope_id ?? ''] ?? new Set(scope.group_ids)

  const share = async (): Promise<string | null> => {
    if (!connectionId) return 'Connect SharePoint first.'
    if (scopes.isPending || groups.isPending)
      return 'Still loading the scopes — try again in a moment.'
    if (scopes.isError || groups.isError)
      return 'The scopes could not be loaded, so nothing was shared. Close and try again.'
    if (scopeList.length === 0) return null
    let failed = 0
    for (const scope of scopeList) {
      const id = scope.source_scope_id ?? ''
      const edited = id in dates
      await serially(() =>
        client.spConfirmScope(
          connectionId,
          scopeBody(id, scope.display_path ?? '', scope, {
            group_ids: [...groupsFor(scope)],
            ...(edited ? { min_modified: dates[id] || null } : {}),
          }),
        ),
      ).catch(() => {
        failed += 1
      })
    }
    await refreshScopes()
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    if (failed > 0)
      return `${pluralize(failed, 'scope')} could not be shared. The rest were applied — try again for the rest.`
    if (relist && widened.length > 0) {
      const relistError = await client
        .spExtract(connectionId, { resync: true })
        .then(() => {
          toast.success('Listing every folder again — queued.')
          setRelist(false)
          return null
        })
        .catch((e: unknown) => detailOf(e))
      if (relistError)
        return `The scopes were saved, but listing the folders again could not be queued: ${relistError}. Untick the option to finish, or use Run now → List every folder again.`
    }
    setShared(scopeList.length)
    return null
  }

  const connectStep: PanelStep = {
    label: 'Connect',
    body: connections.isPending ? (
      <StateView state="loading" message="Loading SharePoint connections…" />
    ) : connections.isError ? (
      <LoadFailed what="the SharePoint connections" query={connections} />
    ) : (
      <ConnectBody
        form={form}
        onForm={(next) => {
          if (next.name !== form.name) setNameError(null)
          if (next.tenantId !== form.tenantId || next.clientId !== form.clientId)
            setIdentityError(null)
          setForm(next)
        }}
        nameError={nameError}
        identityError={identityError}
        existing={existing}
        needsIdentity={needsIdentity}
        chosen={chosen}
        onChosen={(id) => {
          setChosen(id)
          setForm((f) => ({ ...f, tenantId: '', clientId: '' }))
        }}
        serverCertificateEnvs={serverCertificateEnvs}
        serverCredentialsFailed={
          serverCredentials.isError && serverCredentials.fetchStatus === 'idle'
        }
        onRetryServerCredentials={() => void serverCredentials.refetch({ cancelRefetch: false })}
      />
    ),
    submitLabel:
      chosen !== NEW_CONNECTION
        ? 'Continue to scope'
        : spGeneratesOnly(form)
          ? 'Generate certificate'
          : 'Connect',
    busyLabel: chosen === NEW_CONNECTION && spGeneratesOnly(form) ? 'Generating…' : 'Connecting…',
    validate: chosen === NEW_CONNECTION && spGeneratesOnly(form) ? generateOnly : connect,
    finishes: chosen === NEW_CONNECTION && spGeneratesOnly(form),
    clearsError: (message) => FIELD_SUMMARIES.includes(message),
  }

  const scopeStep: PanelStep = {
    label: 'Scope',
    body: connectionId ? (
      <>
        <p>
          Pick the sites, libraries or folders to index. Each one becomes its own collection in the
          Library.
        </p>
        {certificate && <CertificateLine certificate={certificate} />}
        <Note
          items={[
            {
              id: 'restricted',
              tone: 'warn' as const,
              title: 'Restricted site access is not enforced',
              detail:
                "A file on a site with restricted site access or restricted content discovery is readable here by everyone its own permissions name. Confirm with your tenant's IT that neither policy is used on the sites you pick.",
            },
            {
              id: 'open-items',
              tone: 'warn' as const,
              title: 'Custom permission levels can read more',
              detail:
                'A site that defines a custom permission level without “Open Items” is not hidden either. SharePoint may report that level as read. The connection’s document-permissions panel lists such sites after the first walk.',
            },
            ...proposalItems,
          ]}
        />
        {scopes.isPending ? (
          <StateView state="loading" message="Loading confirmed scopes…" />
        ) : scopes.isError ? (
          <LoadFailed what="the confirmed scopes" query={scopes} />
        ) : (
          <ScopeRows
            scopes={scopeList}
            busy={scopeBusy}
            documentPreparation={documentPreparation}
            onSettings={(s, patch) => void updateScopeSettings(s, patch)}
          />
        )}
        {scopeNote}
        <SidePanelSection
          title="Add a site by URL"
          description="For an app registration with Sites.Selected, which cannot list sites: paste each granted site's URL."
        >
          <FormGroup>
            <Label htmlFor="sp-site-url">Site URL</Label>
            <TextInput
              id="sp-site-url"
              value={siteUrl}
              onValueChange={setSiteUrl}
              placeholder="https://yourtenant.sharepoint.com/sites/YourSite"
              autoComplete="off"
              spellCheck={false}
            />
          </FormGroup>
          <div>
            <Button type="button" variant="secondary" size="small" onClick={() => void addSite()}>
              Add site
            </Button>
          </div>
          {siteError && <Note tone="danger">{siteError}</Note>}
        </SidePanelSection>
        <TreePicker
          key={`${connectionId}-${treeVersion}`}
          label="SharePoint sites, libraries and folders"
          rootLabel="Sites"
          noun={{ one: 'scope', other: 'scopes' }}
          load={load}
          search={{
            modes: SP_SEARCH_MODES,
            minLength: 2,
            run: async (term, mode, trail) => {
              try {
                const drive = trail[1]
                const folder = trail.length > 2 ? trail[trail.length - 1] : undefined
                const result = await client.spSearch(connectionId, term, mode as SpSearchMode, {
                  ...(drive ? { drive_id: drive.id } : {}),
                  ...(folder ? { item_id: folder.id } : {}),
                })
                for (const m of result.matches)
                  if (m.drive_id) drives.current.set(m.item_id, m.drive_id)
                const notice = searchNotice(result)
                return {
                  matches: searchMatches(result),
                  ...(notice ? { notice } : {}),
                }
              } catch (error) {
                throw new Error(`Search failed: ${treeErrorText(error)}`, { cause: error })
              }
            },
          }}
          selected={scopeIds}
          onToggle={toggle}
          rowExtra={rowExtra}
        />
      </>
    ) : (
      <StateView state="empty" message="Go back and connect SharePoint first." />
    ),
    submitLabel: 'Continue to share',
  }

  const widened = scopeList
    .filter((scope) => {
      const id = scope.source_scope_id ?? ''
      if (!(id in dates)) return false
      const before = (scope.min_modified?.value ?? scope.min_modified?.own_value ?? '').slice(0, 10)
      const after = dates[id] ?? ''
      return before !== '' && (after === '' || after < before)
    })
    .map((scope) => scope.display_path ?? scope.source_scope_id ?? '')

  const shareStep: PanelStep = {
    label: 'Share',
    body:
      scopes.isPending || groups.isPending ? (
        <StateView state="loading" message="Loading scopes and groups…" />
      ) : scopes.isError || groups.isError ? (
        <LoadFailed what="the share preview" query={scopes.isError ? scopes : groups} />
      ) : scopeList.length === 0 ? (
        <Note tone="neutral">
          No scopes are confirmed yet. Go back to Scope and pick at least one.
        </Note>
      ) : (
        <>
          <p>
            Who gets these collections? A collection with no group is indexed but nobody sees it.
          </p>
          {unique.length > 0 && (
            <Note tone="warn">
              {`${unique.length} of your scopes ${pluralWord(unique.length, 'has its', 'have their')} own SharePoint permissions, which are not copied. Everyone you share a collection with can read all of its files, unless the instance uses the Document read model, where SharePoint decides per document.`}
            </Note>
          )}
          {widened.length > 0 && (
            <Checkbox
              id="sp-relist"
              checked={relist}
              onCheckedChange={(on) => setRelist(on === true)}
            >
              {`List ${pluralWord(widened.length, 'this folder', 'these folders')} again now so older documents are picked up (${widened.join(', ')})`}
            </Checkbox>
          )}
          {scopeList.map((scope) => {
            const id = scope.source_scope_id ?? ''
            const picked = groupsFor(scope)
            return (
              <SidePanelSection
                key={id}
                title={scope.display_path ?? id}
                description={anonymizationText(scope)}
              >
                <CollectionChip scope={scope} />
                {picked.size === 0 && (
                  <Note tone="warn">Indexed but nobody sees it — no group yet.</Note>
                )}
                {(groups.data ?? []).length === 0 ? (
                  <Note tone="neutral">
                    No groups yet. Create one in <AppLink href="/admin/access">Access</AppLink>.
                  </Note>
                ) : (
                  <GroupPicker
                    groups={groups.data ?? []}
                    chosen={picked}
                    disabled={false}
                    onChange={(next) => setChosenGroups((all) => ({ ...all, [id]: next }))}
                  />
                )}
                <FormGroup>
                  <Label htmlFor={`sp-since-${id}`}>Crawl files modified since</Label>
                  <TextInput
                    id={`sp-since-${id}`}
                    type="date"
                    value={
                      id in dates
                        ? (dates[id] ?? '')
                        : (scope.min_modified?.own_value ?? '').slice(0, 10)
                    }
                    onValueChange={(value) => setDates((all) => ({ ...all, [id]: value }))}
                  />
                  <FormGroup.Help>{`${crawlFilterText(scope)}`}</FormGroup.Help>
                </FormGroup>
              </SidePanelSection>
            )
          })}
        </>
      ),
  }

  const steps: PanelStep[] =
    entry.kind === 'new'
      ? [connectStep, scopeStep, shareStep]
      : entry.kind === 'scope'
        ? [scopeStep, shareStep]
        : [shareStep]

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title={
        entry.kind === 'new'
          ? 'Connect SharePoint'
          : entry.kind === 'scope'
            ? 'Add SharePoint scopes'
            : 'Edit SharePoint sharing'
      }
      subtitle="Connect, choose what's in scope, share it — stop after any step."
      label="SharePoint steps"
      steps={steps}
      finishLabel={scopeList.length > 0 ? 'Share & finish' : 'Close'}
      busyLabel="Sharing…"
      onFinish={share}
      result={{
        label: 'Done',
        body:
          certificate && connectionId === null ? (
            <CertificateNote certificate={certificate} identityLater />
          ) : shared !== null ? (
            <Note tone="neutral">
              {`Sharing saved for ${pluralize(shared, 'scope')}. The next crawl indexes them into their collections.`}
            </Note>
          ) : (
            <Note tone="neutral">Nothing to share yet.</Note>
          ),
      }}
    />
  )
}
