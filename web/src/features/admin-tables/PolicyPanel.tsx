import { Button, Switch } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import {
  AppLink,
  ConfirmAction,
  KindTile,
  Note,
  pluralize,
  pluralWord,
  SidePanel,
  SidePanelSection,
} from '../../patterns'
import { useFormSections, type FormValues, type SubmitConfirm } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { policyEligible } from './model'
import type { PolicyClient, PolicyRevision } from './policyApi'
import { compileBody, filtersNothing } from './policyModel'
import { errorText } from './register'
import { NO_RULES, PolicyRules, type AppliedRules } from './PolicyRules'
import { PolicyPreview } from './PolicyPreview'
import { PolicyHistory } from './PolicyHistory'
import type { RegistryRow } from './types'

type Tab = 'policy' | 'rules' | 'preview' | 'history'

interface Draft {
  key: number
  sql: string
  note: string
  origin: 'stored' | 'rules' | 'restore'
  notice?: ReactNode
}

const SQL_HELP =
  'Plain SQL in the DuckDB dialect. Refer to the caller with $user_email, $user_id or $user_groups (a list: list_contains($user_groups, col)). A variable may only stand where a value stands.'

function storedDraft(row: RegistryRow, key = 0): Draft {
  return {
    key,
    sql: row.access_policy_sql ?? '',
    note: row.access_policy_note ?? '',
    origin: 'stored',
  }
}

function unknownGroupWarning(result: unknown): string | null {
  const groups = (result as { policy_unknown_groups?: string[] }).policy_unknown_groups ?? []
  if (groups.length === 0) return null
  return `This policy names ${pluralize(groups.length, 'group')} that ${pluralWord(groups.length, 'does', 'do')} not exist: ${groups.join(', ')}. Nobody is in ${pluralWord(groups.length, 'it', 'them')}, so that audience gets no rows. Use the group's key as shown on Access, for example okta:….`
}

function shareWarning(result: unknown): string | null {
  const data = result as {
    data_app_share_check?: string
    data_app_share_warnings?: { slug: string; kind?: string }[]
    hint?: string
  }
  if (data.data_app_share_check === 'failed')
    return "Agnes couldn't check which shared data apps this policy affects."
  const apps = data.data_app_share_warnings ?? []
  if (apps.length === 0) return null
  const names = apps.map((a) => (a.kind === 'linked' ? `${a.slug} (linked app)` : a.slug))
  return `Shared data apps that use this table: ${names.join(', ')}. ${data.hint ?? ''}`.trim()
}

export function PolicyPanel({
  row,
  client,
  policiesEnabled,
  onClose,
}: {
  row: RegistryRow
  client: PolicyClient
  policiesEnabled: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const [tab, setTab] = useState<Tab>('policy')
  const [draft, setDraft] = useState<Draft>(() => storedDraft(row))
  const [applied, setApplied] = useState<AppliedRules>(NO_RULES)
  const [warnings, setWarnings] = useState<string[]>([])
  const [previewSql, setPreviewSql] = useState<string | null>(null)
  const [clearing, setClearing] = useState(false)
  const [saved, setSaved] = useState(false)
  const [rulesDirty, setRulesDirty] = useState<Record<string, boolean>>({})
  const markRulesDirty = useCallback(
    (part: string, value: boolean) =>
      setRulesDirty((d) => (d[part] === value ? d : { ...d, [part]: value })),
    [],
  )
  const eligible = policyEligible(row)
  const remote = row.query_mode === 'remote'
  const stored = row.access_policy_sql ?? ''
  const name = row.display_name || row.name
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin-tables'] })

  const setServerOnly = useMutation({
    mutationFn: () => client.makeServerOnly(row.id),
    onSuccess: () => {
      toast.success('Table set to server only. Policies can be attached now.')
      void refresh()
    },
  })
  const mapping = useMutation({
    mutationFn: (on: boolean) => client.setMapping(row.id, on),
    onSuccess: (_data, on) => {
      toast.success(
        on
          ? 'Other tables’ policies can now read this table.'
          : 'Other tables’ policies can no longer read this table.',
      )
      void refresh()
    },
  })
  const clear = useMutation({
    mutationFn: () => client.clear(row.id),
    onSuccess: () => {
      toast.success('Access policy cleared.')
      setClearing(false)
      void refresh()
      onClose()
    },
    onError: (error) => {
      setClearing(false)
      toast.error(`Could not clear the policy: ${errorText(error)} Try again.`)
    },
  })

  const load = (next: Omit<Draft, 'key'>) => {
    setDraft((current) => ({ ...next, key: current.key + 1 }))
    setTab('policy')
  }

  const applyRules = async (next: AppliedRules) => {
    setApplied(next)
    const compiled = await client.compile(row.id, compileBody(next.rules, next.combine, next.masks))
    setWarnings(compiled.warnings)
    load({
      sql: compiled.sql,
      note: draft.note,
      origin: 'rules',
      notice: stored
        ? 'The SQL below was built from your rules. Saving replaces the policy saved on this table; the previous version stays in History.'
        : 'The SQL below was built from your rules. Review it, add a note and save.',
    })
  }

  const restore = (revision: PolicyRevision) => {
    load({
      sql: revision.policy_sql ?? '',
      note: revision.policy_note ?? '',
      origin: 'restore',
      notice: `Loaded the version ${revision.saved_by ? `${revision.saved_by} saved` : 'saved'} earlier. Nothing has changed yet: review it and save to apply it.`,
    })
  }

  const confirmFor = (values: FormValues): SubmitConfirm | null => {
    const sql = String(values.sql ?? '').trim()
    if (!sql) return null
    const changesNothing = filtersNothing(sql) && sql !== stored.trim()
    if (!eligible && !remote)
      return {
        title: 'Make this table server only and attach the policy?',
        body: `From now on agnes pull no longer downloads this table and the policy applies to every server-side read. Copies people already pulled stay on their machines unfiltered.${changesNothing ? ' This policy also filters no rows and masks no columns, so everyone with access sees everything.' : ''}`,
        label: 'Make server only and save',
      }
    if (draft.origin === 'rules' && stored && sql !== stored.trim())
      return {
        title: 'Replace the saved policy?',
        body: 'The SQL built from your rules replaces the policy saved on this table. It is overwritten, not merged; the previous version stays in History.',
        label: 'Replace policy',
      }
    if (changesNothing)
      return {
        title: 'Save a policy that changes nothing?',
        body: 'This policy filters no rows and masks no columns, so everyone with access to this table sees everything.',
        label: 'Save anyway',
      }
    return null
  }

  const save = async (values: FormValues) => {
    const sql = String(values.sql ?? '').trim()
    if (!sql) {
      if (stored) await client.clear(row.id)
      toast.success(stored ? 'Access policy cleared.' : 'Nothing to save.')
    } else {
      const result = await client.save(
        row.id,
        sql,
        String(values.note ?? '').trim(),
        !eligible && !remote,
      )
      toast.success('Access policy saved.')
      const warning = shareWarning(result)
      if (warning) toast(warning, 'warning')
      const unknown = unknownGroupWarning(result)
      if (unknown) toast(unknown, 'warning')
    }
    void refresh()
    setSaved(true)
  }

  useEffect(() => {
    if (saved && !forms.dirty) onClose()
  }, [saved, forms.dirty, onClose])

  const dirty = forms.dirty || Object.values(rulesDirty).some(Boolean)

  const policyTab = (
    <>
      {!policiesEnabled ? (
        <Note tone="warn">
          Table access policies are off on this instance. Saved policies are still enforced, but
          none can be attached or changed until an admin turns on access policies in{' '}
          <AppLink href="/admin/server-config">Server config</AppLink>.
        </Note>
      ) : null}
      {!eligible ? (
        <Note
          tone="warn"
          heading="This table is distributed"
          actions={[
            {
              label: setServerOnly.isPending ? 'Setting…' : 'Make it server only',
              onClick: () => setServerOnly.mutate(),
            },
          ]}
        >
          agnes pull downloads it, so a policy here could be routed around by reading the raw
          parquet. Make it server only, or move it to query_mode remote, before attaching a policy.
          Copies already pulled stay on people&apos;s machines unfiltered.
        </Note>
      ) : null}
      {draft.notice ? <Note tone="neutral">{draft.notice}</Note> : null}
      {warnings.length > 0 ? (
        <Note tone="warn" heading="The rules built with warnings">
          {warnings.join(' ')}
        </Note>
      ) : null}
      <SidePanelSection
        title="Use as input for other tables' policies"
        description="Lets another table's policy join against this one (a person to cost centre mapping, for example). It grants nothing and doesn't change who sees this table's rows."
        end={
          <Switch
            aria-label="Use as input for other tables' policies"
            checked={row.policy_mapping === true}
            disabled={mapping.isPending}
            onCheckedChange={(on) => mapping.mutate(on)}
          />
        }
      />
      {!draft.sql && !stored ? (
        <div>
          <Button
            type="button"
            variant="secondary"
            onClick={() =>
              load({ sql: `SELECT * FROM ${row.name}`, note: draft.note, origin: 'stored' })
            }
          >
            Start from the whole table
          </Button>
        </div>
      ) : null}
      {forms.body(
        {
          id: 'policy',
          title: 'Policy',
          fields: [
            {
              kind: 'code',
              name: 'sql',
              label: 'Policy SQL',
              mode: 'text/x-sql',
              placeholder: `SELECT * FROM ${row.name} WHERE …`,
              help: SQL_HELP,
              compareTo: stored || undefined,
              compareLabel: 'Show changes from the saved policy',
              tools: [
                {
                  label: 'Preview this SQL',
                  run: async (value) => {
                    if (!value.trim()) {
                      toast(
                        'There is no SQL to preview. An empty policy clears the saved one when you save.',
                        'warning',
                      )
                      return
                    }
                    setPreviewSql(value.trim())
                    setTab('preview')
                  },
                },
              ],
            },
            {
              kind: 'multiline',
              name: 'note',
              label: 'Why does this policy exist?',
              required: true,
              minRows: 2,
              placeholder: "For example: restrict rows to the caller's cost centre",
              help: 'The next admin who finds this policy needs to know whether it is safe to change.',
              visibleWhen: (values) => String(values.sql ?? '').trim() !== '',
            },
          ],
          values: { sql: draft.sql, note: draft.note },
          submitLabel: 'Save policy',
          submitDisabled: !policiesEnabled,
          submitConfirm: confirmFor,
          onSubmit: save,
        },
        `${row.id}:${draft.key}`,
      )}
      {forms.guard}
    </>
  )

  const body: Record<Tab, ReactNode> = {
    policy: policyTab,
    rules: (
      <PolicyRules
        tableId={row.id}
        remote={remote}
        locked={!policiesEnabled || !eligible}
        client={client}
        applied={applied}
        writtenAsSql={stored !== '' && draft.origin !== 'rules'}
        onOpenPolicy={() => setTab('policy')}
        onBuild={applyRules}
        onDirtyChange={markRulesDirty}
      />
    ),
    preview: (
      <PolicyPreview
        tableId={row.id}
        client={client}
        sql={previewSql}
        source={
          previewSql
            ? 'Previewing the SQL from the Policy tab, unsaved.'
            : stored
              ? 'Previewing the saved policy. To preview changes, use Preview this SQL on the Policy tab.'
              : 'No policy is saved yet. Write one on the Policy tab and use Preview this SQL.'
        }
      />
    ),
    history: (
      <PolicyHistory tableId={row.id} client={client} storedSql={stored} onRestore={restore} />
    ),
  }

  return (
    <>
      <SidePanel
        open
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
        title={name}
        subtitle="Access policy"
        lead={<KindTile kind="table" size={40} />}
        size="wide"
        lockEscape={clearing || dirty}
        tabs={{
          label: 'Policy sections',
          value: tab,
          onChange: (value) => setTab(value as Tab),
          items: [
            { value: 'policy', label: 'Policy' },
            { value: 'rules', label: 'Rules' },
            { value: 'preview', label: 'Preview' },
            { value: 'history', label: 'History' },
          ],
        }}
        bar={
          stored && policiesEnabled
            ? { menu: [{ label: 'Clear policy', danger: true, onSelect: () => setClearing(true) }] }
            : undefined
        }
      >
        <div hidden={tab !== 'policy'}>{body.policy}</div>
        <div hidden={tab !== 'rules'}>{body.rules}</div>
        {tab === 'preview' ? body.preview : null}
        {tab === 'history' ? body.history : null}
      </SidePanel>
      <ConfirmAction
        open={clearing}
        title={`Clear the access policy on ${name}?`}
        body="Everyone with access to this table will see every row and column again. The current version stays in History."
        confirmLabel="Clear policy"
        busyLabel="Clearing…"
        busy={clear.isPending}
        onCancel={() => setClearing(false)}
        onConfirm={() => clear.mutate()}
      />
    </>
  )
}
