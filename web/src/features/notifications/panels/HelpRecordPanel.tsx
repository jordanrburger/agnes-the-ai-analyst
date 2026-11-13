import { Button, FormGroup, Label, Select, TextInput, Tooltip } from '@keboola/design'
import { XIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ApiError } from '../../../api/errors'
import { OutcomeView, StateView, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { call, PEOPLE_KEY } from '../../people/api'
import { capabilitiesApi, holderCapabilitiesKey } from '../../people/capabilitiesApi'
import {
  CAPABILITY_NAME_MAX,
  firstName,
  holderName,
  type CapabilityOut,
  type HelpRecordDecision,
  type HelpRecordList,
  type HelpRecordOut,
} from '../../people/model'
import type { NotificationItem } from '../api'
import { Quote } from './Quote'

export interface HelpRecordPanelProps {
  item: NotificationItem
  recordId: string
  now: Date
}

type Decision = HelpRecordDecision['decision']

export const HELP_RECORDS_KEY = [...PEOPLE_KEY, 'help-records', 'helped'] as const

const helpedRecord = (recordId: string): Promise<HelpRecordList> =>
  call('GET', `/api/v1/help-records?as=helped&limit=1&id=${encodeURIComponent(recordId)}`)

const decide = (recordId: string, body: HelpRecordDecision): Promise<HelpRecordOut> =>
  call('POST', `/api/v1/help-records/${encodeURIComponent(recordId)}/decide`, body)

export const ABOUT_NOT_SURE = 'not-sure'
export const ABOUT_OTHER = 'other'

export function aboutChoices(lists: readonly (readonly CapabilityOut[])[]): CapabilityOut[] {
  const seen = new Set<string>()
  return lists.flat().filter((capability) => {
    if (seen.has(capability.id)) return false
    seen.add(capability.id)
    return (
      capability.state === 'declared' ||
      capability.state === 'confirmed' ||
      capability.state === 'stale'
    )
  })
}

export function confirmBody(about: string, other: string): HelpRecordDecision {
  if (about === ABOUT_OTHER) {
    const name = other.trim()
    return name ? { decision: 'confirm', new_capability: name } : { decision: 'confirm' }
  }
  if (about === ABOUT_NOT_SURE) return { decision: 'confirm' }
  return { decision: 'confirm', capability_id: about }
}

function useAboutChoices(record: HelpRecordOut | null) {
  const enabled = record?.state === 'recorded'
  const agentId = record?.agent.id ?? ''
  const person = record?.helper.email ?? ''
  const ofAgent = useQuery({
    queryKey: holderCapabilitiesKey({ agentId }),
    queryFn: () => capabilitiesApi.ofHolder({ agentId }),
    enabled,
    retry: false,
  })
  const ofOwner = useQuery({
    queryKey: holderCapabilitiesKey({ person }),
    queryFn: () => capabilitiesApi.ofHolder({ person }),
    enabled,
    retry: false,
  })
  if (!ofAgent.isSuccess || !ofOwner.isSuccess) return null
  return aboutChoices([ofAgent.data.items, ofOwner.data.items])
}

function AboutField({
  choices,
  about,
  other,
  disabled,
  onAbout,
  onOther,
}: {
  choices: readonly CapabilityOut[]
  about: string
  other: string
  disabled: boolean
  onAbout: (value: string) => void
  onOther: (value: string) => void
}) {
  const selectId = useId()
  const otherId = useId()
  const items = [
    ...choices.map((capability) => ({
      value: capability.id,
      label: `${capability.name} · ${holderName(capability.holder)}`,
    })),
    { value: ABOUT_NOT_SURE, label: 'Not sure' },
    { value: ABOUT_OTHER, label: 'Something else…' },
  ]
  return (
    <>
      <FormGroup>
        <Label htmlFor={selectId}>This is about…</Label>
        <Select
          id={selectId}
          items={items}
          value={about}
          disabled={disabled}
          onValueChange={onAbout}
        />
      </FormGroup>
      {about === ABOUT_OTHER && (
        <FormGroup>
          <Label htmlFor={otherId}>What it was about</Label>
          <TextInput
            id={otherId}
            value={other}
            maxLength={CAPABILITY_NAME_MAX}
            placeholder="Refund disputes"
            disabled={disabled}
            onValueChange={onOther}
          />
        </FormGroup>
      )}
    </>
  )
}

export function decidedLine(record: HelpRecordOut): string | null {
  if (record.state === 'confirmed')
    return `${firstName(record.helper)}’s card now counts you among the people their agents helped. Only the two of you see this line.`
  if (record.state === 'declined') return 'Nothing is counted.'
  if (record.state === 'hidden') return 'Hidden from both of you.'
  return null
}

function failureText(error: unknown): string {
  if (error instanceof ApiError && error.status === 409)
    return 'This Help Record was already decided. Reload the Inbox to see it.'
  if (error instanceof ApiError && error.status === 404)
    return 'This Help Record is no longer available.'
  return 'The answer was not saved. Try again.'
}

export function HelpRecordPanel({ item, recordId, now }: HelpRecordPanelProps) {
  const queryClient = useQueryClient()
  const records = useQuery({
    queryKey: [...HELP_RECORDS_KEY, recordId],
    queryFn: () => helpedRecord(recordId),
  })
  const [decided, setDecided] = useState<HelpRecordOut | null>(null)
  const [about, setAbout] = useState<string | null>(null)
  const [other, setOther] = useState('')
  const answer = useMutation({
    mutationFn: (decision: Decision) =>
      decide(recordId, decision === 'confirm' ? confirmBody(chosenAbout, other) : { decision }),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (record) => {
      setDecided(record)
      void queryClient.invalidateQueries({ queryKey: HELP_RECORDS_KEY })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
  })

  const found = decided ?? records.data?.items.find((entry) => entry.id === recordId) ?? null
  const choices = useAboutChoices(found)
  const preset = found?.capability?.id
  const chosenAbout =
    about ?? (preset && choices?.some((entry) => entry.id === preset) ? preset : ABOUT_NOT_SURE)

  if (records.isPending) return <StateView state="loading" message="Loading the Help Record…" />
  if (records.isError)
    return (
      <StateView
        state="failed"
        message="The Help Record couldn’t be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void records.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const record = decided ?? records.data.items.find((entry) => entry.id === recordId) ?? null
  if (!record)
    return <StateView state="not_found" message="This Help Record is no longer available." />

  const line = decidedLine(record)
  const open = record.state === 'recorded'
  const busy = answer.isPending
  return (
    <OutcomeView
      mark={<AgentAvatar seed={record.agent.id} size={64} />}
      title={`${firstName(record.helper)}’s agent says it helped you`}
      description={
        <>
          {record.agent.name} · <Timestamp value={record.recorded_at} now={now} />
        </>
      }
      actions={
        open ? (
          <>
            <Button variant="primary" disabled={busy} onClick={() => answer.mutate('confirm')}>
              Yes
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => answer.mutate('decline')}>
              No
            </Button>
            <Tooltip tooltip="Hide" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-sm"
                aria-label="Hide"
                disabled={busy}
                onClick={() => answer.mutate('hide')}
              >
                <XIcon aria-hidden size={16} />
              </Button>
            </Tooltip>
          </>
        ) : record.state !== 'hidden' ? (
          <Button variant="secondary" disabled={busy} onClick={() => answer.mutate('hide')}>
            Hide
          </Button>
        ) : null
      }
      footnote={answer.isError ? failureText(answer.error) : (line ?? item.body ?? undefined)}
    >
      <Quote>{record.what}</Quote>
      {open && choices && (
        <AboutField
          choices={choices}
          about={chosenAbout}
          other={other}
          disabled={busy}
          onAbout={setAbout}
          onOther={setOther}
        />
      )}
    </OutcomeView>
  )
}
