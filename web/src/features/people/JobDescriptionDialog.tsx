import { Button, FormGroup, Label, Switch, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  EditableRows,
  StateView,
  type EditableColumn,
  type EditableRowEntry,
  type RowValues,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { formatNumber } from '../../patterns/numberFormat'
import { PEOPLE_KEY, jobDescriptionKey, peopleApi } from './api'
import {
  JOB_DESCRIPTION_MAX,
  RESPONSIBILITY_CADENCE_MAX,
  RESPONSIBILITY_MAX,
  RESPONSIBILITY_NOTE_MAX,
  RESPONSIBILITY_TEXT_MAX,
  type JobDescriptionOut,
  type Responsibility,
} from './model'

interface Line {
  key: string
  item: Responsibility
}

const tooLong = (max: number) => (value: string) =>
  value.trim().length > max ? `Keep it to ${formatNumber(max)} characters.` : undefined

export function responsibilityTextError(
  value: string,
  values: Readonly<Record<string, string | undefined>>,
): string | undefined {
  if (value.trim() !== '') return tooLong(RESPONSIBILITY_TEXT_MAX)(value)
  const started = (values.note ?? '').trim() !== '' || (values.cadence ?? '').trim() !== ''
  return started ? 'Say what you answer for.' : undefined
}

const COLUMNS: EditableColumn[] = [
  {
    id: 'text',
    header: 'Responsibility',
    kind: 'text',
    placeholder: 'Month-end close',
    validate: responsibilityTextError,
  },
  {
    id: 'note',
    header: 'Note',
    kind: 'text',
    placeholder: 'Optional',
    validate: tooLong(RESPONSIBILITY_NOTE_MAX),
  },
  {
    id: 'cadence',
    header: 'How often',
    kind: 'text',
    placeholder: 'Monthly',
    validate: tooLong(RESPONSIBILITY_CADENCE_MAX),
  },
]

const optional = (value: string | undefined) => {
  const text = (value ?? '').trim()
  return text === '' ? null : text
}

function toResponsibility(values: RowValues): Responsibility {
  return {
    text: (values.text ?? '').trim(),
    note: optional(values.note),
    cadence: optional(values.cadence),
  }
}

function bodyFieldErrors(error: unknown): { text?: string; rest?: string } {
  if (!error) return {}
  const detail = error instanceof ApiError ? error.detail : undefined
  if (Array.isArray(detail)) {
    const textError = detail.find(
      (item: { loc?: unknown[] }) =>
        Array.isArray(item?.loc) && item.loc.length === 2 && item.loc[1] === 'text',
    ) as { msg?: string } | undefined
    if (textError?.msg) return { text: textError.msg.replace(/^Value error, /, '') }
  }
  return { rest: humanError(error) }
}

function valuesOf(item: Responsibility): RowValues {
  return { text: item.text, note: item.note ?? '', cadence: item.cadence ?? '' }
}

function JobDescriptionForm({
  saved,
  onSaved,
  onCancel,
}: {
  saved: JobDescriptionOut
  onSaved: () => void
  onCancel: () => void
}) {
  const textId = useId()
  const helpId = useId()
  const queryClient = useQueryClient()
  const [text, setText] = useState(saved.text)
  const [showHelp, setShowHelp] = useState(!saved.help_counts_hidden)
  const lines = useMemo<Line[]>(
    () => saved.responsibilities.map((item, index) => ({ key: `saved-${index}`, item })),
    [saved],
  )
  const [entries, setEntries] = useState<EditableRowEntry<Line>[] | null>(null)
  const [invalid, setInvalid] = useState(0)
  const [rowsDirty, setRowsDirty] = useState(false)
  const rows = entries ?? lines.map((row) => ({ row, values: valuesOf(row.item) }))
  const changed = rowsDirty || text !== saved.text || showHelp === saved.help_counts_hidden

  const save = useMutation({
    mutationFn: () =>
      peopleApi.saveJobDescription({
        text,
        responsibilities: rows
          .map((entry) => toResponsibility(entry.values))
          .filter((item) => item.text !== ''),
        help_counts_hidden: !showHelp,
      }),
    meta: { success: 'Job description saved.', errorShownInline: true },
    onSuccess: (next) => {
      queryClient.setQueryData(jobDescriptionKey, next)
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onSaved()
    },
  })
  const errors = bodyFieldErrors(save.error)
  const over = text.length > JOB_DESCRIPTION_MAX
  const reason = over
    ? `Shorten the job description to ${formatNumber(JOB_DESCRIPTION_MAX)} characters.`
    : invalid > 0
      ? 'Fix the responsibilities marked in red.'
      : !changed
        ? 'Nothing has changed yet.'
        : undefined

  return (
    <DialogShell
      open
      title="Edit job description"
      size="wide"
      body="What you do and what colleagues can come to you for. Everyone signed in can read it."
      initialFocusId={textId}
      dirty={changed}
      error={errors.rest}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={save.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={save.isPending || reason !== undefined}
            disabledReason={reason}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={errors.text || over ? 'error' : 'default'}>
        <Label htmlFor={textId}>Job description</Label>
        <Textarea
          id={textId}
          value={text}
          minRows={6}
          placeholder="Markdown is fine."
          onValueChange={setText}
        />
        <FormGroup.Help>
          {formatNumber(text.length)} / {formatNumber(JOB_DESCRIPTION_MAX)}
        </FormGroup.Help>
        {(errors.text || over) && (
          <FormGroup.Error role="alert">
            {errors.text ?? `Keep it to ${formatNumber(JOB_DESCRIPTION_MAX)} characters.`}
          </FormGroup.Error>
        )}
      </FormGroup>
      <EditableRows<Line>
        label="Responsibilities"
        rows={lines}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.item.text || 'New responsibility'}
        columns={COLUMNS}
        initial={(row) => valuesOf(row.item)}
        empty="No responsibilities yet."
        removable
        add={
          rows.length < RESPONSIBILITY_MAX
            ? {
                label: 'Add responsibility',
                create: (current) => ({
                  key: `new-${current.length}-${Date.now()}`,
                  item: { text: '', note: null, cadence: null },
                }),
              }
            : undefined
        }
        onChange={(next, bad) => {
          setEntries(next)
          setInvalid(bad)
        }}
        onDirtyChange={setRowsDirty}
        disabled={save.isPending}
      />
      <FormGroup>
        <Label htmlFor={helpId}>Show how many people my agents helped</Label>
        <Switch id={helpId} checked={showHelp} onCheckedChange={setShowHelp} />
      </FormGroup>
    </DialogShell>
  )
}

export function JobDescriptionDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const saved = useQuery({
    queryKey: jobDescriptionKey,
    queryFn: peopleApi.jobDescription,
    enabled: open,
  })
  const close = onClose
  if (!open) return null
  if (!saved.data)
    return (
      <DialogShell
        open
        title="Edit job description"
        onDismiss={close}
        actions={
          <Button variant="invisible" onClick={close}>
            Cancel
          </Button>
        }
      >
        {saved.isError ? (
          <StateView
            state="failed"
            message={`Your job description could not be loaded. ${humanError(saved.error)}`}
            action={
              <Button variant="secondary" onClick={() => void saved.refetch()}>
                Try again
              </Button>
            }
          />
        ) : (
          <StateView state="loading" message="Loading your job description" />
        )}
      </DialogShell>
    )
  return <JobDescriptionForm saved={saved.data} onSaved={close} onCancel={close} />
}
