import {
  Button,
  FormGroup,
  Label,
  PasswordInput,
  RadioGroup,
  Select,
  Switch,
  TextInput,
} from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useBrand } from '../../../brand'
import { ConfirmAction } from '../../../patterns/ConfirmAction'
import { DialogShell } from '../../../patterns/DialogShell'
import { EditableRows } from '../../../patterns/EditableRows'
import {
  SettingsConfirmationRequired,
  type SettingsChange,
  type SettingItem,
} from '../../../patterns/settingsParts'
import { toast } from '../../../patterns/toast'
import type { ServerConfigApi, SettingsResponse } from '../api'
import {
  EFFORTS,
  kindBlocked,
  kindOptions,
  lockOf,
  mainChanges,
  mainForm,
  namedForm,
  needsKey,
  problemsOf,
  providersChange,
  refusalOf,
  sameForm,
  sameSettings,
  takesEffort,
  withProvider,
  type FormProblems,
  type ProviderForm,
  type Refusal,
} from './model'

export type DialogTarget = { main: true } | { main: false; name: string | null }

type Save = (changes: SettingsChange[], confirmations: string[]) => Promise<string>

interface Asking {
  flag: string
  title: string
  body: string
}

const failedText = (brandName: string): string =>
  `${brandName} couldn’t save this provider. Check its fields and try again.`
const AUTOMATIC_EFFORT = 'automatic'

export function ProviderDialog({
  target,
  data,
  items,
  client,
  save,
  chatFollowsMain = false,
  onClose,
}: {
  target: DialogTarget
  data: SettingsResponse
  items: SettingItem[]
  client: ServerConfigApi
  save: Save
  chatFollowsMain?: boolean
  onClose: () => void
}) {
  const brand = useBrand()
  const main = target.main
  const adding = !target.main && target.name === null
  const [start] = useState(() => (target.main ? mainForm(data) : namedForm(data, target.name)))
  const [form, setForm] = useState<ProviderForm>(start)
  const [shown, setShown] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<Refusal | null>(null)
  const [asking, setAsking] = useState<Asking | null>(null)
  const [modelSearch, setModelSearch] = useState('')
  const [configSaved, setConfigSaved] = useState(false)
  const [modelRows] = useState(() => start.models.map((model) => ({ id: model, model })))
  const queryClient = useQueryClient()

  const problems = problemsOf(form, data, { main, adding: adding && !configSaved })
  const dirty = !sameForm(form, start)
  const set = (patch: Partial<ProviderForm>) => {
    setForm((f) => ({ ...f, ...patch }))
    setRefusal(null)
  }
  const at = (field: keyof FormProblems) =>
    (shown ? problems[field] : undefined) ?? (refusal?.field === field ? refusal.text : undefined)
  const name = main ? 'the main provider' : form.name || 'the provider'
  const title = main ? 'Edit the main provider' : adding ? 'Add a provider' : `Edit ${form.name}`

  const changes = (): SettingsChange[] => {
    if (configSaved || sameSettings(form, start)) return []
    return main ? mainChanges(items, start, form) : providersChange(items, withProvider(data, form))
  }

  const run = async (confirmations: string[]) => {
    setBusy(true)
    setRefusal(null)
    const key = form.key.trim()
    const keyFirst = main && !!key && needsKey(form.kind)
    if (keyFirst) {
      try {
        await client.setAiKey(key)
      } catch (err) {
        setBusy(false)
        setRefusal({ field: 'key', text: refusalOf(err, 'Paste it again and save.').text })
        return
      }
    }
    try {
      const pending = changes()
      if (pending.length) await save(pending, confirmations)
    } catch (err) {
      setBusy(false)
      if (err instanceof SettingsConfirmationRequired) {
        setAsking({ flag: err.confirmation, title: err.title, body: err.body })
        return
      }
      setAsking(null)
      setRefusal(refusalOf(err, failedText(brand.full)))
      return
    }
    setAsking(null)
    setConfigSaved(true)
    if (key && needsKey(form.kind) && !keyFirst) {
      try {
        await client.setProviderKey(form.name, key)
        await queryClient.invalidateQueries({ queryKey: ['server-config'] })
      } catch (err) {
        setBusy(false)
        setRefusal({
          field: 'key',
          text: `Saved ${name}, but not its key. ${refusalOf(err, 'Paste it again and save.').text}`,
        })
        return
      }
    }
    setBusy(false)
    if (keyFirst) await queryClient.invalidateQueries({ queryKey: ['server-config'] })
    const chatMoves = main && chatFollowsMain && !sameSettings(form, start)
    toast.success(
      adding
        ? `Added ${form.name}.`
        : `Saved ${name}.${chatMoves ? ' Chat uses it from its next message.' : ''}`,
    )
    onClose()
  }

  const submit = () => {
    setShown(true)
    if (Object.keys(problems).length) return
    void run([])
  }

  const kinds = kindOptions(data)
  const lock = (key: string) => (main ? lockOf(items, key) : undefined)
  const kindLock = lock('ai.provider')
  const addressLock = lock('ai.base_url')
  const projectLock = lock('ai.vertex.project_id')
  const regionLock = lock('ai.vertex.region')
  return (
    <DialogShell
      open
      title={title}
      body={
        main
          ? `${brand.full}’s own AI calls (summaries, analysis and checks) go here.`
          : `Another AI service next to the main provider. ${brand.full} uses it for any task or chat that is set to one of its models.`
      }
      dirty={dirty}
      error={refusal && !refusal.field ? refusal.text : undefined}
      initialFocusId={adding ? 'ai-provider-name' : undefined}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy || !dirty}
            disabledReason={!dirty && !busy ? 'Nothing has changed yet.' : undefined}
            onClick={submit}
          >
            {busy ? 'Saving…' : adding ? 'Add provider' : 'Save'}
          </Button>
        </>
      }
    >
      {adding && (
        <FormGroup state={at('name') ? 'error' : 'default'}>
          <Label htmlFor="ai-provider-name">Name</Label>
          <TextInput
            id="ai-provider-name"
            value={form.name}
            placeholder="openrouter"
            onValueChange={(next) => set({ name: next.trim().toLowerCase() })}
          />
          <FormGroup.Help>
            Lowercase letters, digits, dashes and underscores. It can’t be changed later.
          </FormGroup.Help>
          {at('name') && <FormGroup.Error role="alert">{at('name')}</FormGroup.Error>}
        </FormGroup>
      )}
      <FormGroup state={at('kind') ? 'error' : 'default'}>
        <Label id="ai-provider-kind">Type</Label>
        <RadioGroup
          aria-labelledby="ai-provider-kind"
          variant="radio-block"
          orientation="vertical"
          value={form.kind || null}
          onValueChange={(kind) => set({ kind })}
        >
          {kinds.map((k) => {
            const blocked = k.value !== start.kind ? kindBlocked(data, k.value) : undefined
            return (
              <RadioGroup.Item
                key={k.value}
                value={k.value}
                disabled={!!blocked || !!kindLock}
                description={blocked ?? k.about}
              >
                {k.label}
              </RadioGroup.Item>
            )
          })}
        </RadioGroup>
        {kindLock && <FormGroup.Help>{kindLock}</FormGroup.Help>}
        {at('kind') && <FormGroup.Error role="alert">{at('kind')}</FormGroup.Error>}
      </FormGroup>
      {form.kind === 'openai_compat' && (
        <FormGroup state={at('address') ? 'error' : 'default'}>
          <Label htmlFor="ai-provider-address">Address</Label>
          <TextInput
            id="ai-provider-address"
            value={form.address}
            placeholder="https://llm.example.com/v1"
            disabled={!!addressLock}
            onValueChange={(address) => set({ address })}
          />
          <FormGroup.Help>
            {addressLock ?? 'The service’s address, for example LiteLLM, OpenRouter or vLLM.'}
          </FormGroup.Help>
          {at('address') && <FormGroup.Error role="alert">{at('address')}</FormGroup.Error>}
        </FormGroup>
      )}
      {!main && form.kind === 'openai_compat' && (
        <FormGroup state={at('anthropicAddress') ? 'error' : 'default'}>
          <Switch
            checked={form.anthropicOn}
            onCheckedChange={(on: boolean) => set({ anthropicOn: on })}
          >
            Also speaks the Anthropic format
          </Switch>
          <FormGroup.Help>
            Turn this on when the same service also takes Anthropic-format calls, as a LiteLLM
            gateway does. Chat’s Claude calls can then go through it.
          </FormGroup.Help>
          {form.anthropicOn && (
            <>
              <Label htmlFor="ai-provider-anthropic-address">Anthropic address</Label>
              <TextInput
                id="ai-provider-anthropic-address"
                value={form.anthropicAddress}
                placeholder="https://llm.example.com"
                onValueChange={(anthropicAddress) => set({ anthropicAddress })}
              />
              <FormGroup.Help>
                The part before /v1/messages. It uses this provider’s key, and the server must allow
                its host.
              </FormGroup.Help>
            </>
          )}
          {at('anthropicAddress') && (
            <FormGroup.Error role="alert">{at('anthropicAddress')}</FormGroup.Error>
          )}
        </FormGroup>
      )}
      {form.kind === 'vertex' && (
        <>
          <FormGroup state={at('project') ? 'error' : 'default'}>
            <Label htmlFor="ai-provider-project">Google Cloud project</Label>
            <TextInput
              id="ai-provider-project"
              value={form.project}
              placeholder="my-project"
              disabled={!!projectLock}
              onValueChange={(project) => set({ project })}
            />
            <FormGroup.Help>
              {projectLock ?? 'The project that runs and pays for the calls.'}
            </FormGroup.Help>
            {at('project') && <FormGroup.Error role="alert">{at('project')}</FormGroup.Error>}
          </FormGroup>
          <FormGroup state={at('region') ? 'error' : 'default'}>
            <Label htmlFor="ai-provider-region">Region</Label>
            <TextInput
              id="ai-provider-region"
              value={form.region}
              placeholder="global"
              disabled={!!regionLock}
              onValueChange={(region) => set({ region })}
            />
            <FormGroup.Help>
              {regionLock ?? 'Such as global, eu, us or europe-west1. Empty means global.'}
            </FormGroup.Help>
            {at('region') && <FormGroup.Error role="alert">{at('region')}</FormGroup.Error>}
          </FormGroup>
        </>
      )}
      {!main && (
        <FormGroup state={at('models') ? 'error' : 'default'}>
          <Label id="ai-provider-models">Models</Label>
          <FormGroup.Help>
            The model IDs this provider serves, exactly as the provider names them.
            {form.kind === 'openai_compat' && ' Leave empty for a server that only search uses.'}
          </FormGroup.Help>
          <EditableRows<{ id: string; model: string }>
            label="Models"
            rows={modelRows}
            rowKey={(row) => row.id}
            rowLabel={(row) => row.model || 'New model'}
            columns={[
              {
                id: 'model',
                header: 'Model ID',
                kind: 'text',
                placeholder: 'gpt-5.1',
                validate: (value, _values, all) =>
                  !value.trim()
                    ? 'Enter a model ID.'
                    : all.filter((v) => v.model?.trim() === value.trim()).length > 1
                      ? 'This model is already listed.'
                      : undefined,
              },
            ]}
            initial={(row) => ({ model: row.model })}
            add={{
              label: 'Add model',
              create: (entries) => ({ id: `new-${entries.length}-${Date.now()}`, model: '' }),
            }}
            removable
            empty="No models yet."
            search={{
              value: modelSearch,
              onChange: setModelSearch,
              searchText: (_row, values) => values.model ?? '',
            }}
            onChange={(entries) =>
              set({ models: entries.map((e) => (e.values.model ?? '').trim()).filter(Boolean) })
            }
          />
          {at('models') && <FormGroup.Error role="alert">{at('models')}</FormGroup.Error>}
        </FormGroup>
      )}
      {!main && takesEffort(form.kind) && (
        <FormGroup>
          <Label htmlFor="ai-provider-effort">Reasoning effort</Label>
          <Select
            id="ai-provider-effort"
            items={[
              { value: AUTOMATIC_EFFORT, label: 'Automatic' },
              { value: 'none', label: 'Off' },
              ...EFFORTS.map((e) => ({ value: e, label: e.charAt(0).toUpperCase() + e.slice(1) })),
            ]}
            value={form.effort || AUTOMATIC_EFFORT}
            onValueChange={(value) =>
              value && set({ effort: String(value) === AUTOMATIC_EFFORT ? '' : String(value) })
            }
          />
          <FormGroup.Help>
            Off asks the provider to disable reasoning when the model supports it.
          </FormGroup.Help>
        </FormGroup>
      )}
      {adding && form.kind && needsKey(form.kind) && (
        <FormGroup state={at('key') ? 'error' : 'default'}>
          <Label htmlFor="ai-provider-key">Key</Label>
          <PasswordInput
            id="ai-provider-key"
            autoComplete="off"
            value={form.key}
            placeholder="Paste the key"
            onValueChange={(key) => set({ key })}
          />
          <FormGroup.Help>
            {form.kind === 'openai_compat' && !form.models.length && !form.anthropicOn
              ? 'Search sends this key to the server. Leave it empty if the server takes none.'
              : 'Calls to this provider fail until it has a key.'}{' '}
            A saved key is never shown again.
          </FormGroup.Help>
          {at('key') && <FormGroup.Error role="alert">{at('key')}</FormGroup.Error>}
        </FormGroup>
      )}
      {!adding && form.kind && needsKey(form.kind) && (
        <FormGroup.Help>Its key is saved on the provider’s card, not here.</FormGroup.Help>
      )}
      {!needsKey(form.kind) && form.kind && (
        <FormGroup.Help>
          Google Cloud signs {brand.full} in with the server’s own account, so no key is needed.
        </FormGroup.Help>
      )}
      <ConfirmAction
        open={asking !== null}
        title={asking?.title ?? ''}
        body={asking?.body}
        tone="primary"
        cancelLabel="Back"
        confirmLabel="Confirm and save"
        busyLabel="Saving…"
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => asking && void run([asking.flag])}
      />
    </DialogShell>
  )
}
