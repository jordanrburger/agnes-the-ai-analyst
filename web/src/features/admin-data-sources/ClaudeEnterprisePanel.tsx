import { ButtonInline, Checkbox, Collapsible, FormGroup, Label, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, FactList, Note, PanelSteps, type PanelStep } from '../../patterns'
import type { AdminDataSourcesClient } from './api'
import {
  CE_PACKAGE,
  CE_SOURCE_TYPE,
  CE_TABLES,
  EMPTY_CE_FORM,
  checkCeForm,
  connectClaudeEnterprise,
  provisionClaudeEnterprise,
  type CeForm,
  type CeSetup,
} from './claudeEnterprise'

export interface ClaudeEnterprisePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: AdminDataSourcesClient
}

const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

export function ClaudeEnterprisePanel({ open, onOpenChange, client }: ClaudeEnterprisePanelProps) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState<CeForm>(EMPTY_CE_FORM)
  const [connectionId, setConnectionId] = useState<string | null>(null)
  const [withPackage, setWithPackage] = useState(true)
  const [setup, setSetup] = useState<CeSetup | null>(null)
  const [seededFor, setSeededFor] = useState<string | null>(null)

  const existing = useQuery({
    queryKey: ['admin-data-sources', 'connections', CE_SOURCE_TYPE],
    queryFn: () => client.connections(CE_SOURCE_TYPE),
    enabled: open,
  })
  const stored = existing.data?.find((c) => c.is_default)
  const hasKey = Boolean(stored?.has_secret)
  if (stored && seededFor !== stored.id) {
    setSeededFor(stored.id)
    const saved = typeof stored.config === 'object' && stored.config ? stored.config : {}
    setForm((f) => ({
      ...f,
      name: stored.name,
      backfillDays: String(saved.backfill_days ?? f.backfillDays),
      refreshDays: String(saved.refresh_days ?? f.refreshDays),
    }))
  }

  const set = (key: keyof CeForm) => (value: string) => setForm((f) => ({ ...f, [key]: value }))

  const connect = async (): Promise<string | null> => {
    const problem = checkCeForm(form, hasKey)
    if (problem) return problem
    try {
      setConnectionId(await connectClaudeEnterprise(client, form))
    } catch (error) {
      return messageOf(error)
    }
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    return null
  }

  const finish = async (): Promise<string | null> => {
    if (!connectionId) return 'Connect first.'
    const outcome = await provisionClaudeEnterprise(client, connectionId, withPackage)
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    if (outcome.tables.length === 0) return outcome.problems.join(' ')
    setSetup(outcome)
    return null
  }

  const connectStep: PanelStep = {
    label: 'Connect',
    body: (
      <>
        <Note tone="neutral">
          Only the primary owner of your Claude Enterprise organization can create this key, in
          claude.ai under Organization settings, API. It needs the read:analytics scope.
        </Note>
        <FormGroup>
          <Label htmlFor="ce-name">Connection name</Label>
          <TextInput
            id="ce-name"
            value={form.name}
            onValueChange={set('name')}
            autoComplete="off"
            required
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="ce-key">Analytics API key</Label>
          <TextInput
            id="ce-key"
            type="password"
            value={form.apiKey}
            onValueChange={set('apiKey')}
            placeholder={hasKey ? 'Stored. Paste a new key to replace it.' : 'Paste key here'}
            autoComplete="off"
            required={!hasKey}
          />
          <FormGroup.Help>Stored in the server vault, never echoed back.</FormGroup.Help>
        </FormGroup>
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>Advanced</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content className="tw:flex tw:flex-col tw:gap-3 tw:pt-3">
            <FormGroup>
              <Label htmlFor="ce-backfill">First pull, days back</Label>
              <TextInput
                id="ce-backfill"
                inputMode="numeric"
                value={form.backfillDays}
                onValueChange={set('backfillDays')}
                autoComplete="off"
              />
              <FormGroup.Help>
                How much history the first sync reads. 30 is a good start.
              </FormGroup.Help>
            </FormGroup>
            <FormGroup>
              <Label htmlFor="ce-refresh">Re-pull window, days</Label>
              <TextInput
                id="ce-refresh"
                inputMode="numeric"
                value={form.refreshDays}
                onValueChange={set('refreshDays')}
                autoComplete="off"
              />
              <FormGroup.Help>
                Recent days are read again on every sync because Anthropic revises them. The first
                week of a month also re-reads the whole previous month.
              </FormGroup.Help>
            </FormGroup>
          </Collapsible.Content>
        </Collapsible>
      </>
    ),
    submitLabel: 'Save & test',
    busyLabel: 'Saving and testing…',
    validate: connect,
  }

  const accessStep: PanelStep = {
    label: 'Access',
    body: (
      <>
        <FactList
          label="Tables"
          facts={CE_TABLES.map((t) => ({
            label: t.name,
            value: `${t.summary} · daily 05:00 UTC`,
          }))}
        />
        <FormGroup>
          <Checkbox
            id="ce-package"
            checked={withPackage}
            onCheckedChange={(on) => setWithPackage(on === true)}
          >
            Create the “{CE_PACKAGE.name}” data package with a row rule
          </Checkbox>
          <FormGroup.Help>
            Each person sees only the rows with their own email. Admins see every row. If row rules
            are switched off on this instance, they are switched on.
          </FormGroup.Help>
        </FormGroup>
        {!withPackage && (
          <Note tone="warn">
            Without the package the tables have no row rule and no one but admins can read them. Add
            them to a data package and set a rule in Tables yourself.
          </Note>
        )}
      </>
    ),
    submitLabel: withPackage ? 'Create package & finish' : 'Register & finish',
  }

  const allBundled = setup !== null && setup.bundled.length === CE_TABLES.length

  const done = setup ? (
    <>
      {allBundled ? (
        <Note tone="neutral" heading="The data package is ready">
          {`“${setup.packageName}” holds both tables and every person reads only their own rows. Nobody has it yet: share it with the people or groups who should see their usage.`}
        </Note>
      ) : setup.bundled.length > 0 ? (
        <Note tone="warn" heading="The data package is only partly ready">
          {`The package holds ${setup.bundled.join(', ')} only. The other table is not in it, so only admins can read it. Fix the problem below and run this again.`}
        </Note>
      ) : (
        <Note tone="warn">
          The tables are registered without a row rule, so only admins can read them. Fix the
          problem below and run this again.
        </Note>
      )}
      {setup.bundled.length > 0 && (
        <p>
          <AppLink href="/admin/data-packages">Share the package in Data packages</AppLink>
        </p>
      )}
      {setup.policiesEnabledNow && (
        <Note tone="warn">
          Row rules were switched off on this instance, so they were switched on.
        </Note>
      )}
      {setup.syncError ? (
        <Note tone="warn">{`The tables are registered, but starting the first sync failed: ${setup.syncError}`}</Note>
      ) : (
        <Note tone="neutral">
          First sync started. It reads the usage of the last few weeks, then runs every day at 05:00
          UTC.
        </Note>
      )}
      <FactList
        label="What was set up"
        facts={[
          { label: 'Connection', value: form.name },
          { label: 'First pull', value: `${form.backfillDays} days back` },
          { label: 'Re-pull window', value: `${form.refreshDays} days` },
          { label: 'Tables', value: CE_TABLES.map((t) => t.name).join(', ') },
          { label: 'Sync', value: 'Daily at 05:00 UTC' },
          {
            label: 'Data package',
            value: setup.bundled.length > 0 ? CE_PACKAGE.name : 'None',
          },
          {
            label: 'Row rule',
            value:
              setup.secured.length > 0
                ? `On ${setup.secured.join(', ')}: each person reads only the rows with their own email, admins read every row.`
                : 'None',
          },
        ]}
      />
      {setup.problems.length > 0 && (
        <Note
          items={setup.problems.map((text, i) => ({
            id: `ce-problem-${i}`,
            tone: 'warn',
            title: text,
          }))}
        />
      )}
    </>
  ) : null

  return (
    <PanelSteps
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          setSetup(null)
          setConnectionId(null)
          setSeededFor(null)
          setForm(EMPTY_CE_FORM)
        }
        onOpenChange(next)
      }}
      title="Connect Claude Enterprise"
      subtitle="Connect the key, create the data package with a row rule, then share it."
      label="Claude Enterprise steps"
      steps={[connectStep, accessStep]}
      finishLabel={withPackage ? 'Create package & finish' : 'Register & finish'}
      busyLabel="Setting up…"
      onFinish={finish}
      result={{ label: 'Done', body: done }}
    />
  )
}
