import { Button, FormGroup, Label, PasswordInput, Select, TextInput } from '@keboola/design'
import { useEffect, useRef, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { Repository, RepositoryBody } from './api'

type ScheduleMode = 'daily' | 'disabled' | 'custom'

interface Schedule {
  mode: ScheduleMode
  time: string
  custom: string
}

const MODES: { value: ScheduleMode; label: string }[] = [
  { value: 'daily', label: 'Daily' },
  { value: 'disabled', label: 'Disabled' },
  { value: 'custom', label: 'Custom' },
]

const FALLBACK = 'daily 03:30'

export function parseSchedule(raw: string | null | undefined, fallback?: string | null): Schedule {
  if (raw === null || raw === undefined) return parseSchedule(fallback || FALLBACK, FALLBACK)
  const time = /^daily (\d{2}:\d{2})$/.exec((fallback ?? '').trim())?.[1] ?? '03:30'
  if (!raw) return { mode: 'disabled', time, custom: '' }
  const daily = /^daily (\d{2}:\d{2})$/.exec(raw.trim())
  if (daily?.[1]) return { mode: 'daily', time: daily[1], custom: '' }
  return { mode: 'custom', time, custom: raw }
}

export function buildSchedule({ mode, time, custom }: Schedule): string {
  if (mode === 'disabled') return ''
  if (mode === 'daily') return `daily ${time}`
  return custom.trim()
}

export interface RepositoryDialogProps {
  open: boolean
  current: Repository | null
  busy: boolean
  onCancel: () => void
  onSave: (body: RepositoryBody) => void
}

export function RepositoryDialog({ open, current, busy, onCancel, onSave }: RepositoryDialogProps) {
  const editing = Boolean(current?.configured)
  const original = editing ? current?.sync_schedule : null
  const fallback = current?.sync_schedule_default
  const [url, setUrl] = useState('')
  const [branch, setBranch] = useState('')
  const [schedule, setSchedule] = useState<Schedule>(parseSchedule(null))
  const [token, setToken] = useState('')
  const wasOpen = useRef(false)
  useEffect(() => {
    const opened = open && !wasOpen.current
    wasOpen.current = open
    if (!opened) return
    setUrl(editing ? (current?.url ?? '') : '')
    setBranch(editing ? (current?.branch ?? '') : '')
    setSchedule(parseSchedule(original, fallback))
    setToken('')
  }, [open, editing, current, original, fallback])

  const valid =
    url.trim() !== '' &&
    (schedule.mode !== 'daily' || /^\d{2}:\d{2}$/.test(schedule.time)) &&
    (schedule.mode !== 'custom' || schedule.custom.trim() !== '')

  const submit = () => {
    const body: RepositoryBody = { url: url.trim() }
    if (branch.trim()) body.branch = branch.trim()
    const next = buildSchedule(schedule)
    if (next !== buildSchedule(parseSchedule(original, fallback))) body.sync_schedule = next
    if (token) body.token = token
    onSave(body)
  }

  return (
    <DialogShell
      open={open}
      title={editing ? 'Edit template repository' : 'Link template repository'}
      initialFocusId="iw-url"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={submit}
            disabled={busy}
            disabledReason={
              url.trim() === ''
                ? 'Enter the repository URL.'
                : valid
                  ? undefined
                  : 'Complete the sync schedule.'
            }
          >
            {busy ? 'Saving…' : editing ? 'Save changes' : 'Link repository'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="iw-url">Repository URL</Label>
        <TextInput
          id="iw-url"
          value={url}
          onValueChange={setUrl}
          placeholder="https://github.com/your-org/analyst-template.git"
          disabled={busy}
        />
        <FormGroup.Help>HTTPS clone URL of the template repository.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="iw-branch">Branch</Label>
        <TextInput id="iw-branch" value={branch} onValueChange={setBranch} disabled={busy} />
        <FormGroup.Help>Leave empty to use the repository's default branch.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="iw-schedule-mode">Auto-sync</Label>
        <Select
          id="iw-schedule-mode"
          items={MODES}
          value={schedule.mode}
          onValueChange={(value) =>
            setSchedule({ ...schedule, mode: String(value) as ScheduleMode })
          }
        />
      </FormGroup>
      {schedule.mode === 'daily' && (
        <FormGroup>
          <Label htmlFor="iw-schedule-time">Time (UTC)</Label>
          <TextInput
            id="iw-schedule-time"
            placeholder="03:30"
            value={schedule.time}
            onValueChange={(time) => setSchedule({ ...schedule, time })}
            disabled={busy}
          />
        </FormGroup>
      )}
      {schedule.mode === 'custom' && (
        <FormGroup>
          <Label htmlFor="iw-schedule-custom">Schedule</Label>
          <TextInput
            id="iw-schedule-custom"
            value={schedule.custom}
            onValueChange={(custom) => setSchedule({ ...schedule, custom })}
            placeholder="e.g. every 15m, every 2h, daily 03:00,15:00"
            disabled={busy}
          />
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor="iw-token">Personal access token</Label>
        <PasswordInput
          id="iw-token"
          value={token}
          onValueChange={setToken}
          autoComplete="new-password"
          placeholder={current?.has_token ? 'Leave blank to keep the stored token' : undefined}
          disabled={busy}
        />
        <FormGroup.Help>Stored securely · Never written to repository files.</FormGroup.Help>
      </FormGroup>
    </DialogShell>
  )
}
