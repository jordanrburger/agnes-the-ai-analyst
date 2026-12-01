import {
  Button,
  Checkbox,
  FormGroup,
  Label,
  Select,
  Textarea,
  TextInput,
  type SelectItem,
  type SelectItemGroup,
} from '@keboola/design'
import { useId, type Ref } from 'react'
import { Note } from '../../patterns'
import { CadenceEditor } from '../../patterns/CadenceEditor'
import { zoneWords, type Cadence } from '../../patterns/cadence'
import { cadencePreview } from './cadence'
import {
  NAME_MAX,
  SCHEDULE_LIMIT,
  skillKey,
  skillSplit,
  type ScheduleDraft,
  type SkillEntry,
} from './schedules'

const NO_SKILL = 'none'

function skillItems(
  skills: readonly SkillEntry[] | null,
  plugins: readonly string[],
): (SelectItem | SelectItemGroup)[] {
  const none: SelectItem = { value: NO_SKILL, label: 'No skill — write the prompt yourself' }
  if (skills === null) return [none, { value: 'loading', label: 'Loading skills…', disabled: true }]
  const item = (skill: SkillEntry): SelectItem => ({
    value: skillKey(skill),
    label: `${skill.name || skill.skill_name} — ${skill.plugin_name}`,
  })
  const { own, other } = skillSplit(skills, plugins)
  if (!own.length) return [none, ...other.map(item)]
  return [
    none,
    { label: 'From this agent’s plugins', items: own.map(item) },
    ...(other.length ? [{ label: 'Other skills you can access', items: other.map(item) }] : []),
  ]
}

export interface ScheduleFormProps {
  draft: ScheduleDraft
  editedName: string
  asked: string | null
  count: number
  skills: readonly SkillEntry[] | null
  plugins: readonly string[]
  zone: string
  now: Date
  busy: boolean
  error: string | null
  nameRef: Ref<HTMLInputElement>
  promptRef: Ref<HTMLTextAreaElement>
  onChange: (draft: ScheduleDraft) => void
  onCadence: (cadence: Cadence) => void
  onSkill: (key: string) => void
  onSave: () => void
  onCancel: () => void
  cancelable?: boolean
}

export function ScheduleForm({
  draft,
  editedName,
  asked,
  count,
  skills,
  plugins,
  zone,
  now,
  busy,
  error,
  nameRef,
  promptRef,
  onChange,
  onCadence,
  onSkill,
  onSave,
  onCancel,
  cancelable = false,
}: ScheduleFormProps) {
  const ids = { name: useId(), skill: useId(), prompt: useId(), cadence: useId() }
  const editing = draft.editing !== null
  const atLimit = !editing && count >= SCHEDULE_LIMIT
  const set = (fields: Partial<ScheduleDraft>) => onChange({ ...draft, ...fields })
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" role="group" aria-labelledby={ids.cadence}>
      <h4 id={ids.cadence} className="tw:m-0">
        {editing ? `Edit “${editedName}”` : 'Add a scheduled run'}
      </h4>
      <FormGroup>
        <Label htmlFor={ids.name}>Name</Label>
        <TextInput
          ref={nameRef}
          id={ids.name}
          value={draft.name}
          maxLength={NAME_MAX}
          autoComplete="off"
          placeholder="e.g. Morning briefing"
          onValueChange={(name) => set({ name })}
        />
        <FormGroup.Help>Unique per agent.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label>How often</Label>
        <FormGroup.Help>In your time zone {zoneWords(zone)}.</FormGroup.Help>
        <CadenceEditor
          cadence={draft.cadence}
          custom={draft.schedule}
          zone={zone}
          now={now}
          disabled={busy}
          preview={cadencePreview(draft.cadence, draft.timezone, zone, now)}
          customHelp={
            <>
              Formats: <code>every 30m</code> / <code>every 2h</code> · <code>daily 07:00</code>{' '}
              (comma-separate several times) · <code>cron 0 7 * * 1-5</code>, with the word{' '}
              <code>cron</code> first. Custom times are{' '}
              {draft.timezone ? `in ${draft.timezone}` : 'UTC'}.
            </>
          }
          onCadence={onCadence}
          onCustom={(schedule) => set({ schedule })}
        />
      </FormGroup>
      <FormGroup>
        <Label id={ids.skill}>Skill</Label>
        <Select
          aria-labelledby={ids.skill}
          value={draft.skill || NO_SKILL}
          items={skillItems(skills, plugins)}
          onValueChange={(key) => onSkill(key === NO_SKILL ? '' : key)}
        />
        <FormGroup.Help>Optional; picking one drafts the prompt for you.</FormGroup.Help>
      </FormGroup>
      {asked && (
        <Note tone="warn" heading="Its last run asked:">
          “{asked}” Answer it in the prompt, so the next run doesn’t need to ask. The question stops
          asking for you once a run succeeds.
        </Note>
      )}
      <FormGroup>
        <Label htmlFor={ids.prompt}>Prompt</Label>
        <Textarea
          ref={promptRef}
          id={ids.prompt}
          value={draft.prompt}
          minRows={3}
          maxRows={10}
          placeholder="e.g. Prepare the morning briefing from the latest data."
          onValueChange={(prompt) => set({ prompt })}
        />
        <FormGroup.Help>What the agent is asked on every run.</FormGroup.Help>
      </FormGroup>
      <Checkbox
        checked={!draft.enabled}
        onCheckedChange={(paused) => set({ enabled: paused !== true })}
      >
        Paused
      </Checkbox>
      {error && (
        <Note tone="danger" role="alert">
          {error}
        </Note>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {editing ? (
          <>
            <Button type="button" variant="primary" disabled={busy} onClick={onSave}>
              Update schedule
            </Button>
            <Button type="button" variant="invisible" onClick={onCancel}>
              Cancel
            </Button>
          </>
        ) : (
          <>
            <Button
              type="button"
              variant="primary"
              disabled={busy}
              disabledReason={
                atLimit ? `An agent can have at most ${SCHEDULE_LIMIT} schedules.` : undefined
              }
              onClick={onSave}
            >
              {atLimit ? `Limit reached (${SCHEDULE_LIMIT})` : 'Add schedule'}
            </Button>
            {cancelable ? (
              <Button type="button" variant="invisible" onClick={onCancel}>
                Cancel
              </Button>
            ) : null}
          </>
        )}
      </div>
      <FormGroup.Help>
        {editing
          ? 'A changed cadence counts from now — the next run is its next tick, never an immediate one.'
          : 'A new schedule doesn’t fire immediately — its first run is the next cadence tick.'}
      </FormGroup.Help>
    </div>
  )
}
