import { Button, Tooltip } from '@keboola/design'
import { XIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../../api/errors'
import { OutcomeView, StateView, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { call, PEOPLE_KEY } from '../../people/api'
import {
  firstName,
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

const helpedRecords = (): Promise<HelpRecordList> =>
  call('GET', '/api/v1/help-records?as=helped&limit=200')

const decide = (recordId: string, decision: Decision): Promise<HelpRecordOut> =>
  call('POST', `/api/v1/help-records/${encodeURIComponent(recordId)}/decide`, { decision })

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
  const records = useQuery({ queryKey: HELP_RECORDS_KEY, queryFn: helpedRecords })
  const [decided, setDecided] = useState<HelpRecordOut | null>(null)
  const answer = useMutation({
    mutationFn: (decision: Decision) => decide(recordId, decision),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (record) => {
      setDecided(record)
      void queryClient.invalidateQueries({ queryKey: HELP_RECORDS_KEY })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
  })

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
    </OutcomeView>
  )
}
