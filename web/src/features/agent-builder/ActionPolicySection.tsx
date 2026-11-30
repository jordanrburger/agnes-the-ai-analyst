import {
  Button,
  Checkbox,
  FormGroup,
  Label,
  SearchInput,
  Select,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useId, type ReactNode } from 'react'
import { Note, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import {
  FILTER_FROM,
  dropKept,
  kindHint,
  optionLabel,
  policyLoss,
  policySummary,
  setDraft,
  setMode,
  updateModel,
  type Arg,
  type Draft,
  type PolicyView,
  type ToolModel,
} from './actionPolicyModel'
import type { SectionChrome } from './SectionLoadFailure'
import type { MoreWork } from './useMoreWork'

type Policy = MoreWork['policy']

const SHOWN_LOST = 5

function lossText(view: PolicyView, saved: Record<string, unknown>): string | null {
  const loss = policyLoss(view, saved)
  if (!loss) return null
  const shown = loss.lostNames.slice(0, SHOWN_LOST).join(', ')
  const more = loss.lostCount - SHOWN_LOST
  return `Saving this limits the agent's connection tools to ${pluralize(loss.keptCount, 'tool')} in chats, schedules and report actions. It loses ${pluralize(loss.lostCount, 'tool')} that read data: ${shown}${more > 0 ? ` and ${more} more` : ''}.`
}

const MODES: { value: Draft['mode']; label: string }[] = [
  { value: 'none', label: 'Anything the agent decides' },
  { value: 'fixed', label: 'Always this value' },
  { value: 'allowed', label: 'One of these values' },
]

function CheckRow({
  label,
  checked,
  disabled,
  onChange,
  children,
}: {
  label: ReactNode
  checked: boolean
  disabled: boolean
  onChange: (checked: boolean) => void
  children?: ReactNode
}) {
  const id = useId()
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <Checkbox
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(value) => onChange(value === true)}
      />
      <Label htmlFor={id}>{label}</Label>
      {children}
    </span>
  )
}

function FixedInput({
  arg,
  value,
  disabled,
  onChange,
}: {
  arg: Arg
  value: string
  disabled: boolean
  onChange: (value: string) => void
}) {
  if (arg.kind === 'enum' || arg.kind === 'boolean')
    return (
      <Select
        aria-label={`${arg.name} value`}
        items={
          arg.kind === 'boolean'
            ? [
                { value: 'true', label: 'true' },
                { value: 'false', label: 'false' },
              ]
            : arg.options.map((option, index) => ({
                value: String(index),
                label: optionLabel(option),
              }))
        }
        value={value}
        disabled={disabled}
        onValueChange={(next) => onChange(next ?? '')}
      />
    )
  return (
    <TextInput
      aria-label={`${arg.name} value`}
      value={value}
      inputMode={arg.kind === 'integer' ? 'numeric' : arg.kind === 'number' ? 'decimal' : undefined}
      maxLength={arg.kind === 'string' ? 512 : undefined}
      autoComplete="off"
      disabled={disabled}
      onValueChange={onChange}
    />
  )
}

function AllowedInput({
  arg,
  draft,
  disabled,
  onChange,
}: {
  arg: Arg
  draft: Draft
  disabled: boolean
  onChange: (allowed: string[]) => void
}) {
  if (arg.kind === 'enum' || arg.kind === 'boolean') {
    const options =
      arg.kind === 'boolean'
        ? [
            { raw: 'true', label: 'true' },
            { raw: 'false', label: 'false' },
          ]
        : arg.options.map((option, index) => ({ raw: String(index), label: optionLabel(option) }))
    return (
      <span className="tw:flex tw:flex-wrap tw:gap-3">
        {options.map((option) => (
          <CheckRow
            key={option.raw}
            label={option.label}
            checked={draft.allowed.includes(option.raw)}
            disabled={disabled}
            onChange={(on) =>
              onChange([
                ...draft.allowed.filter((raw) => raw !== option.raw),
                ...(on ? [option.raw] : []),
              ])
            }
          />
        ))}
      </span>
    )
  }
  return (
    <Textarea
      aria-label={`${arg.name} allowed values`}
      value={draft.allowed.join('\n')}
      minRows={3}
      placeholder="One value per line"
      disabled={disabled}
      onValueChange={(value) => onChange(value.split('\n'))}
    />
  )
}

function ArgField({
  model,
  arg,
  policy,
  view,
}: {
  model: ToolModel
  arg: Arg
  policy: Policy
  view: PolicyView
}) {
  const modeId = useId()
  const change = (next: (model: ToolModel) => ToolModel) =>
    policy.edit(updateModel(view, model.tool.tool_id, next))
  const label = (
    <span className="tw:text-sm">
      <strong>{arg.name}</strong> <span className="tw:text-muted-foreground">{kindHint(arg)}</span>
      {arg.description && (
        <span className="tw:block tw:text-muted-foreground">{arg.description}</span>
      )}
    </span>
  )
  if (arg.name in model.kept)
    return (
      <FormGroup>
        {label}
        <Note
          tone="warn"
          actions={[
            {
              label: 'Remove this restriction',
              onClick: () => change((current) => dropKept(current, arg.name)),
            },
          ]}
        >
          Kept as saved: {JSON.stringify(model.kept[arg.name])}. This form cannot edit it.
        </Note>
      </FormGroup>
    )
  if (!arg.kind)
    return (
      <FormGroup>
        {label}
        <FormGroup.Help>
          Not constrainable here: only text, number, yes/no and fixed-list arguments can be limited.
        </FormGroup.Help>
      </FormGroup>
    )
  const draft = model.drafts[arg.name] ?? { mode: 'none', fixed: '', allowed: [] }
  return (
    <FormGroup>
      <span id={modeId}>{label}</span>
      <Select
        aria-labelledby={modeId}
        items={MODES}
        value={draft.mode}
        disabled={policy.busy}
        onValueChange={(value) => {
          const mode = MODES.find((option) => option.value === value)?.value
          if (mode) change((current) => setMode(current, arg, mode))
        }}
      />
      {draft.mode === 'fixed' && (
        <FixedInput
          arg={arg}
          value={draft.fixed}
          disabled={policy.busy}
          onChange={(fixed) => change((current) => setDraft(current, arg.name, { fixed }))}
        />
      )}
      {draft.mode === 'allowed' && (
        <AllowedInput
          arg={arg}
          draft={draft}
          disabled={policy.busy}
          onChange={(allowed) => change((current) => setDraft(current, arg.name, { allowed }))}
        />
      )}
    </FormGroup>
  )
}

function ToolRow({ model, policy, view }: { model: ToolModel; policy: Policy; view: PolicyView }) {
  const tool = model.tool
  const on = !!view.on[tool.tool_id]
  const usable = tool.usable_in_action_mode !== false
  const extra = Object.keys(model.kept).filter(
    (name) => !model.args.some((arg) => arg.name === name),
  )
  return (
    <BuilderItem
      title={
        <CheckRow
          label={<strong>{tool.name}</strong>}
          checked={on}
          disabled={policy.busy || (!usable && !on)}
          onChange={(checked) =>
            policy.edit({ ...view, on: { ...view.on, [tool.tool_id]: checked } })
          }
        >
          {tool.mutating && (
            <span className="tw:text-sm tw:text-muted-foreground">changes data</span>
          )}
        </CheckRow>
      }
    >
      {!usable && (
        <Note tone="warn">
          Not usable in an action: this connection uses one shared login, and an action always signs
          in as the reader.{on ? ' Untick it to save.' : ''}
        </Note>
      )}
      {tool.description && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{tool.description}</p>
      )}
      {on &&
        (model.args.length ? (
          model.args.map((arg) => (
            <ArgField key={arg.name} model={model} arg={arg} policy={policy} view={view} />
          ))
        ) : (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            This tool publishes no argument list, so its values cannot be limited here.
            {Object.keys(model.kept).length ? ' Existing limits stay as saved.' : ''}
          </p>
        ))}
      {on && extra.length > 0 && (
        <Note
          tone="warn"
          actions={extra.map((name) => ({
            label: `Remove ${name}`,
            onClick: () =>
              policy.edit(updateModel(view, tool.tool_id, (current) => dropKept(current, name))),
          }))}
        >
          Saved limits this form cannot show, kept as they are:{' '}
          {extra.map((name) => `${name} ${JSON.stringify(model.kept[name])}`).join('; ')}
        </Note>
      )}
    </BuilderItem>
  )
}

function ToolList({ policy, view }: { policy: Policy; view: PolicyView }) {
  const query = policy.query.trim().toLowerCase()
  const models = view.models.filter(
    (model) =>
      !query ||
      [model.tool.name, model.tool.description ?? '', model.tool.source_name]
        .join(' ')
        .toLowerCase()
        .includes(query),
  )
  const sources = [...new Set(models.map((model) => model.tool.source_name))]
  if (!sources.length)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {view.models.length
          ? 'No tool matches the filter.'
          : 'This agent reaches no connected tools. Connect an MCP server and give the agent access to it first.'}
      </p>
    )
  return (
    <>
      {sources.map((source) => (
        <BuilderItem key={source} title={source}>
          {models
            .filter((model) => model.tool.source_name === source)
            .map((model) => (
              <ToolRow key={model.tool.tool_id} model={model} policy={policy} view={view} />
            ))}
        </BuilderItem>
      ))}
    </>
  )
}

export function ActionPolicySection({
  chrome,
  work,
  reportActions,
}: {
  chrome: SectionChrome
  work: MoreWork
  reportActions: boolean
}) {
  const policy = work.policy
  const view = policy.view
  const loss = policy.dirty && view ? lossText(view, policy.saved) : null
  const notices = [...(loss ? [loss] : []), ...policy.warnings]
  return (
    <BuilderSection
      {...chrome}
      title="Action policy"
      note="the connection tools it may use, everywhere"
      summary={policySummary(view, !!policy.loadError)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Choose the tools of its connections this agent may call, and limit the values it may use.
        Once saved, the policy limits its connection tools to these everywhere: in chats, on
        schedules and in report actions. Built-in tools are not affected.
      </p>
      <Note tone="neutral">
        In a report, this agent can run as an action: a reader prepares it, checks the exact task,
        and approves it, and the agent then makes one write using only the tools you allow here,
        with the reader's own sign-in. Without an allowed tool the agent cannot be used as an
        action.
      </Note>
      {!reportActions && (
        <Note tone="warn">
          Report actions are switched off on this instance, so the agent cannot run as a report
          action yet. The policy still limits its connection tools in chats and on schedules.
        </Note>
      )}
      {policy.loading ? (
        <StateView state="loading" message="Loading tools…" />
      ) : policy.loadError || !view ? (
        <Note tone="danger" role="alert">
          {policy.loadError}
        </Note>
      ) : (
        <>
          {view.models.length > FILTER_FROM && (
            <SearchInput
              aria-label="Filter tools"
              placeholder="Filter tools"
              value={policy.query}
              disableDebounce
              disabled={policy.busy}
              onValueChange={policy.setQuery}
            />
          )}
          <ToolList policy={policy} view={view} />
          {view.orphans.map((id) => (
            <BuilderItem
              key={id}
              title={
                <CheckRow
                  label={<strong>{id}</strong>}
                  checked={!!view.on[id]}
                  disabled={policy.busy}
                  onChange={(checked) =>
                    policy.edit({ ...view, on: { ...view.on, [id]: checked } })
                  }
                />
              }
            >
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                Saved, but the agent cannot reach this tool right now. Its limits are kept as they
                are; untick to remove it.
              </p>
            </BuilderItem>
          ))}
          {notices.length > 0 && (
            <Note tone="warn">
              {notices.map((notice) => (
                <span key={notice} className="tw:block">
                  {notice}
                </span>
              ))}
            </Note>
          )}
          {policy.dirty && (
            <span className="tw:flex tw:items-center tw:gap-3">
              <span className="tw:text-sm tw:text-muted-foreground">
                Not saved yet. Use Save at the top.
              </span>
              <Button
                variant="secondary"
                size="small"
                disabled={policy.busy}
                onClick={policy.revert}
              >
                Revert
              </Button>
            </span>
          )}
          {policy.error && (
            <Note tone="danger" role="alert">
              {policy.error}
            </Note>
          )}
        </>
      )}
    </BuilderSection>
  )
}
