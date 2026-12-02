import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { Note, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { RaiseBudgetDialog } from '../budget/RaiseBudgetDialog'
import { BuilderSection } from '../../patterns/BuilderShell'
import { ChipField } from './ChipField'
import {
  canResetExec,
  effectiveDiffs,
  executionSummary,
  loadFailure,
  loadFailureSummary,
  runReviewHint,
  runtimeHint,
  type ExecForm,
  type RunReview,
  type Runtime,
} from '../agent-settings/autonomyModel'
import { SectionLoadFailure, type SectionChrome } from './SectionLoadFailure'
import type { Autonomy } from '../agent-settings/useAutonomy'

const RUNTIMES: { value: Runtime; label: string }[] = [
  { value: 'sandbox', label: 'Sandbox (shell and files)' },
  { value: 'tools', label: 'Tools only (no sandbox)' },
]

const RUN_REVIEWS: { value: RunReview; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'background', label: 'Runs nobody waits for' },
  { value: 'always', label: 'Every run' },
]

const DEFAULT_TEMPLATE = '__default__'

function ReadOnlyField({ label, value, hint }: { label: string; value: string; hint: string }) {
  const id = useId()
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <TextInput id={id} value={value} readOnly />
      <FormGroup.Help>{hint}</FormGroup.Help>
    </FormGroup>
  )
}

function NumberField({
  label,
  value,
  ceiling,
  unit,
  hint,
  disabled,
  onChange,
}: {
  label: string
  value: string
  ceiling: number
  unit?: string
  hint?: string
  disabled: boolean
  onChange: (value: string) => void
}) {
  const id = useId()
  return (
    <FormGroup>
      <Label htmlFor={id}>
        {label} — at most {ceiling}
        {unit ? ` ${unit}` : ''}
      </Label>
      <TextInput
        id={id}
        value={value}
        inputMode="decimal"
        placeholder="Instance default"
        autoComplete="off"
        disabled={disabled}
        onValueChange={onChange}
      />
      {hint && <FormGroup.Help>{hint}</FormGroup.Help>}
    </FormGroup>
  )
}

export function ExecutionSection({
  chrome,
  autonomy,
  toolsRuntime,
  modelRouting,
  technical = true,
}: {
  chrome: SectionChrome
  autonomy: Autonomy
  toolsRuntime: boolean
  modelRouting: boolean
  technical?: boolean
}) {
  const execution = autonomy.execution
  const ids = { runtime: useId(), review: useId(), template: useId() }
  const [raising, setRaising] = useState(false)
  const stops = execution.data?.budget_stops
  const agentId = autonomy.target?.id ?? null
  const failure = execution.error ? loadFailure(execution.error) : null
  const data = execution.data
  const form = execution.form
  const set = <K extends keyof ExecForm>(key: K, value: ExecForm[K]) =>
    form && execution.setForm({ ...form, [key]: value })
  const policy = data?.policy
  const diffs = data ? effectiveDiffs(data) : []
  const resettable = !!form && !!data && canResetExec(form, data)
  const reviewed =
    toolsRuntime &&
    modelRouting &&
    (form?.runtime ?? execution.runtime) === 'tools' &&
    (form?.runReview ?? execution.runReview) !== 'off'
  return (
    <BuilderSection
      {...chrome}
      title="Execution"
      note={
        toolsRuntime
          ? 'where its runs execute and how they are bounded'
          : 'how its runs are bounded'
      }
      summary={
        failure
          ? loadFailureSummary(failure)
          : executionSummary(
              data,
              form?.runtime ?? execution.runtime,
              toolsRuntime,
              execution.dirty,
              reviewed,
            )
      }
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {!technical ? 'Per-run limits, always inside the bounds your admin sets.' : null}
        {!technical
          ? null
          : toolsRuntime
            ? modelRouting
              ? 'Runtime, answer review, sandbox'
              : 'Runtime, sandbox'
            : 'Sandbox'}{' '}
        {technical
          ? ' image, extra network egress for workflow steps and per-run limits — always inside the bounds your admin sets.'
          : null}
      </p>
      {failure ? (
        <SectionLoadFailure kind={failure} what="Execution settings" />
      ) : !data || !form || !policy ? (
        <StateView state="loading" message="Loading execution settings…" />
      ) : (
        <>
          {!technical ? null : toolsRuntime ? (
            <FormGroup>
              <Label id={ids.runtime}>Runtime — unattended runs</Label>
              <Select
                aria-labelledby={ids.runtime}
                items={RUNTIMES}
                value={form.runtime}
                disabled={execution.busy}
                onValueChange={(value) => {
                  const runtime = RUNTIMES.find((option) => option.value === value)?.value
                  if (runtime) set('runtime', runtime)
                }}
              />
              <FormGroup.Help>{runtimeHint(form.runtime)}</FormGroup.Help>
            </FormGroup>
          ) : (
            execution.runtime === 'tools' && (
              <ReadOnlyField
                label="Runtime"
                value="Sandbox"
                hint="It is set to tools only, which is off on this instance, so its unattended runs use a sandbox."
              />
            )
          )}
          {!technical ? null : toolsRuntime && modelRouting && form.runtime === 'tools' ? (
            <FormGroup>
              <Label id={ids.review}>Review answers before delivery</Label>
              <Select
                aria-labelledby={ids.review}
                items={RUN_REVIEWS}
                value={form.runReview}
                disabled={execution.busy}
                onValueChange={(value) => {
                  const runReview = RUN_REVIEWS.find((option) => option.value === value)?.value
                  if (runReview) set('runReview', runReview)
                }}
              />
              <FormGroup.Help>{runReviewHint(form.runReview)}</FormGroup.Help>
            </FormGroup>
          ) : (
            execution.runReview !== 'off' && (
              <ReadOnlyField
                label="Review answers before delivery"
                value="Off"
                hint="It is set to review answers, but that needs tools only and your admin's Route AI calls by task setting, so its answers are delivered unreviewed."
              />
            )
          )}
          {!technical ? null : policy.allowed_templates.length ? (
            <FormGroup>
              <Label id={ids.template}>Sandbox template</Label>
              <Select
                aria-labelledby={ids.template}
                items={[
                  { value: DEFAULT_TEMPLATE, label: 'Default image' },
                  ...policy.allowed_templates.map((name) => ({ value: name, label: name })),
                ]}
                value={form.template || DEFAULT_TEMPLATE}
                disabled={execution.busy}
                onValueChange={(value) =>
                  set('template', !value || value === DEFAULT_TEMPLATE ? '' : value)
                }
              />
            </FormGroup>
          ) : (
            <ReadOnlyField
              label="Sandbox template"
              value="Default image"
              hint="Your admin has not allowed any other template."
            />
          )}
          {!technical ? null : policy.allowed_egress_hosts.length ? (
            <ChipField
              label="Extra egress hosts — workflow steps only"
              values={form.hosts}
              draft={form.hostsDraft}
              placeholder="e.g. api.github.com"
              busy={execution.busy}
              help={`A workflow step of this agent may reach only these hosts. Each host must match one your admin allows: ${policy.allowed_egress_hosts.join(' ')}`}
              onChange={(hosts, hostsDraft) => execution.setForm({ ...form, hosts, hostsDraft })}
            />
          ) : (
            <ReadOnlyField
              label="Extra egress hosts"
              value="None"
              hint="Your admin allows no extra egress."
            />
          )}
          <NumberField
            label="Max turns per message"
            value={form.maxTurns}
            ceiling={policy.max_turns_ceiling}
            disabled={execution.busy}
            onChange={(value) => set('maxTurns', value)}
          />
          <NumberField
            label="Tool timeout"
            value={form.toolTimeout}
            ceiling={policy.tool_timeout_s_ceiling}
            unit="seconds"
            hint={
              toolsRuntime
                ? 'Per tool call on tools only; a per-turn allowance in the sandbox.'
                : 'A per-turn allowance in the sandbox.'
            }
            disabled={execution.busy}
            onChange={(value) => set('toolTimeout', value)}
          />
          <NumberField
            label="Run budget"
            value={form.budget}
            ceiling={policy.run_budget_usd_ceiling}
            unit="USD"
            hint="Per session: a scheduled or triggered run is one session; a chat shares it across its messages."
            disabled={execution.busy}
            onChange={(value) => set('budget', value)}
          />
          {stops && stops.count > 0 && agentId && (
            <Note
              tone="warn"
              heading={`${pluralize(stops.count, 'run')} stopped at a budget in the last ${pluralize(stops.days, 'day')}`}
              actions={[{ label: 'Raise budget', onClick: () => setRaising(true) }]}
            >
              Each stopped because its next answer would have cost more than what was left of the
              budget.
            </Note>
          )}
          <NumberField
            label="Run duration"
            value={form.runMinutes}
            ceiling={policy.max_run_minutes_ceiling}
            unit="minutes"
            hint="How long one agent API, schedule or trigger run may take. Applies only while the agent runtime that enforces it is on."
            disabled={execution.busy}
            onChange={(value) => set('runMinutes', value)}
          />
          {diffs.length > 0 && (
            <Note tone="warn">
              Your admin has tightened the bounds since this was saved. Runs get:{' '}
              {diffs.join(' · ')}.
            </Note>
          )}
          {execution.message && (
            <Note tone="danger" role="alert">
              {execution.message}
            </Note>
          )}
          {(execution.dirty || resettable) && (
            <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
              {execution.dirty && (
                <span className="tw:text-sm tw:text-muted-foreground">
                  Not saved yet. Use Save at the top.
                </span>
              )}
              {resettable && (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={execution.busy}
                  onClick={execution.reset}
                >
                  Reset to defaults
                </Button>
              )}
              {execution.dirty && (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={execution.busy}
                  onClick={execution.revert}
                >
                  Revert
                </Button>
              )}
            </span>
          )}
        </>
      )}
      {agentId && (
        <RaiseBudgetDialog
          api={autonomy.api}
          open={raising}
          onClose={() => setRaising(false)}
          stop={null}
          agentId={agentId}
          agentDirty={execution.dirty}
        />
      )}
    </BuilderSection>
  )
}
