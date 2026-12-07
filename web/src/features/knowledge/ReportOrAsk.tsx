import { Button, Combobox, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ChoiceList } from '../../patterns'
import type { OverflowMenuItem } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { improvementApi } from '../improvement/api'
import {
  intentChoices,
  joinNames,
  reportErrorText,
  reportsApi,
  SELF_OWNED_ROLE,
  type ReportIntent,
  type ReportTarget,
} from './report'
import { matchesAllTerms } from '../../patterns/quickFilter'

const NOTE_MAX = 2000
const NOTE_ID = 'knowledge-report-note'

interface AreaOption {
  value: string
  label: string
}

function RadioDot({ checked }: { checked: boolean }) {
  return (
    <span
      aria-hidden
      style={{
        boxSizing: 'border-box',
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        width: 16,
        height: 16,
        marginTop: 5,
        borderRadius: '50%',
        border: `1.5px solid ${checked ? 'var(--ds-primary)' : 'var(--ds-border-strong, var(--ds-border))'}`,
      }}
    >
      {checked ? (
        <span
          style={{ width: 8, height: 8, borderRadius: '50%', background: 'var(--ds-primary)' }}
        />
      ) : null}
    </span>
  )
}

function GoesTo({
  loading,
  needsArea,
  noOwner,
  names,
  role,
}: {
  loading: boolean
  needsArea: boolean
  noOwner: boolean
  names: string[]
  role: string
}) {
  const text = loading
    ? 'Finding who it goes to…'
    : needsArea
      ? 'Choose a domain to see who it goes to.'
      : role === SELF_OWNED_ROLE || (noOwner && names.length === 0)
        ? names.length > 0
          ? `You look after this. It goes to ${joinNames(names)}.`
          : 'You look after this. It will be filed for the admins.'
        : noOwner
          ? `Goes to ${names.length > 0 ? joinNames(names) : 'admins'}. ${role ? `${role[0]!.toUpperCase()}${role.slice(1)}.` : 'Nobody owns this yet.'}`
          : `Goes to ${joinNames(names)}${role ? `, ${role}` : ''}`
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" aria-live="polite">
      {text}
    </p>
  )
}

export function ReportOrAskDialog({
  api,
  target,
  onClose,
}: {
  api: ApiClient
  target: ReportTarget | null
  onClose: () => void
}) {
  const client = useMemo(() => reportsApi(api), [api])
  const queryClient = useQueryClient()
  const [intent, setIntent] = useState<ReportIntent>('wrong')
  const [note, setNote] = useState('')
  const [areaId, setAreaId] = useState<string | null>(null)
  const targetKey = target ? `${target.type}:${target.id}` : ''

  useEffect(() => {
    setIntent('wrong')
    setNote('')
    setAreaId(null)
  }, [targetKey])

  const route = useQuery({
    queryKey: ['knowledge', 'report-route', targetKey, intent, areaId],
    queryFn: () => client.route(target!, intent, areaId),
    enabled: target !== null,
    retry: false,
  })
  const needsArea = route.data?.needs_area === true
  const areas = useQuery({
    queryKey: ['knowledge', 'report-areas'],
    queryFn: async (): Promise<AreaOption[]> =>
      (await improvementApi(api).domains()).map((d) => ({ value: d.id, label: d.name })),
    enabled: target !== null && needsArea,
    staleTime: 5 * 60_000,
  })

  const send = useMutation({
    mutationFn: () => client.send(target!, intent, note.trim(), areaId),
    onSuccess: (result) => {
      toast.success(
        result.sent_to.length > 0 ? `Sent to ${joinNames(result.sent_to)}` : 'Filed for the admins',
      )
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      onClose()
    },
    onError: (error) => toast.error(reportErrorText(error)),
  })

  const choices = intentChoices(target?.type ?? 'metric')
  const allowed = route.data?.intents
  const onlyWrong = target?.type === 'decision' || target?.type === 'decision_request'
  const visible = choices.filter(
    (c) => !target?.hide?.includes(c.value) && (!onlyWrong || c.value === 'wrong'),
  )
  const shown = allowed ? visible.filter((c) => allowed.includes(c.value)) : visible
  const current = visible.find((c) => c.value === intent) ?? visible[0] ?? choices[0]!
  const recipients = route.data?.recipients ?? []
  const names = recipients.map((r) => r.name)
  const role = recipients[0]?.role ?? ''
  const noteRequired = current.value === 'wrong'
  const notReadyReason =
    target === null || !route.isSuccess
      ? 'Finding who to send it to…'
      : needsArea && areaId === null
        ? 'Pick a domain first.'
        : noteRequired && note.trim() === ''
          ? 'Say what’s wrong first.'
          : undefined
  const sendLabel =
    names.length > 0
      ? `Send to ${joinNames(names)}`
      : route.data?.no_owner
        ? 'Send to admins'
        : 'Send'
  const unreachable = route.isError

  const areaPicker: ReactNode = needsArea ? (
    <FormGroup>
      <Label htmlFor="knowledge-report-area">Domain</Label>
      <Combobox<AreaOption>
        id="knowledge-report-area"
        items={areas.data ?? []}
        value={(areas.data ?? []).find((a) => a.value === areaId) ?? null}
        allowClear={false}
        filter={(option, query) => matchesAllTerms(option.label, query)}
        itemToStringLabel={(option) => option.label}
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(next) => setAreaId(next ? next.value : null)}
      />
    </FormGroup>
  ) : null

  return (
    <DialogShell
      open={target !== null}
      title="Report or ask"
      body={target ? `About ${target.name}` : undefined}
      onDismiss={() => !send.isPending && onClose()}
      initialFocusId={NOTE_ID}
      error={unreachable ? reportErrorText(route.error) : undefined}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={send.isPending} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={send.isPending}
            disabledReason={notReadyReason}
            onClick={() => send.mutate()}
          >
            {send.isPending ? 'Sending…' : sendLabel}
          </Button>
        </>
      }
    >
      <ChoiceList
        label="What’s going on?"
        items={shown.map((c) => ({
          value: c.value,
          title: c.title,
          description: c.description,
          leading: <RadioDot checked={c.value === intent} />,
        }))}
        value={intent}
        onChange={(next) => setIntent(next)}
        describe="always"
      />
      {areaPicker}
      <GoesTo
        loading={route.isPending && target !== null}
        needsArea={needsArea}
        noOwner={route.data?.no_owner === true}
        names={names}
        role={role}
      />
      <FormGroup>
        <Label htmlFor={NOTE_ID}>
          {current.label}
          {noteRequired ? null : <span className="tw:text-muted-foreground"> optional</span>}
        </Label>
        <Textarea
          id={NOTE_ID}
          value={note}
          onValueChange={setNote}
          maxLength={NOTE_MAX}
          placeholder={current.placeholder}
          disabled={send.isPending}
        />
      </FormGroup>
    </DialogShell>
  )
}

export function useReportOrAsk(api: ApiClient) {
  const [target, setTarget] = useState<ReportTarget | null>(null)
  return {
    open: setTarget,
    dialog: <ReportOrAskDialog api={api} target={target} onClose={() => setTarget(null)} />,
  }
}

export type ReportOrAsk = ReturnType<typeof useReportOrAsk>

export function ReportButton({
  report,
  target,
}: {
  report: (target: ReportTarget) => void
  target: ReportTarget
}) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={() => report(target)}>
      Report or ask
    </Button>
  )
}

export function menuWithReport(
  menu: OverflowMenuItem[] | undefined,
  enabled: boolean,
  report: (target: ReportTarget) => void,
  target: ReportTarget,
): OverflowMenuItem[] | undefined {
  const items = [
    ...(menu ?? []),
    ...(enabled ? [{ label: 'Report or ask', onSelect: () => report(target) }] : []),
  ]
  return items.length > 0 ? items : undefined
}
