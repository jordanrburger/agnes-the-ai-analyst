import { Button, FormGroup, Label, Select, Tooltip } from '@keboola/design'
import { XIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { humanError } from '../../../api/errorMessages'
import { ApiError } from '../../../api/errors'
import { AppLink, OutcomeView, StateView, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { PEOPLE_KEY } from '../../people/api'
import {
  CAPABILITIES_KEY,
  capabilitiesApi,
  capabilityEvidenceKey,
} from '../../people/capabilitiesApi'
import {
  firstName,
  holderName,
  type CapabilityEvidenceAsk,
  type CapabilityOut,
} from '../../people/model'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { currentBrand } from '../../../brand'

export interface CapabilityEvidencePanelProps {
  item: NotificationItem
  evidenceKey: string
  now: Date
  onHide: (item: NotificationItem) => void
}

export const NOT_SURE = 'not-sure'

const PRIVATE = 'Nobody else sees which piece of work it was.'

export function evidenceAnsweredLine(
  ask: CapabilityEvidenceAsk,
  chosen: CapabilityOut | null,
): string | null {
  const name = holderName(ask.holder)
  if (ask.state === 'declined') return 'Nothing is counted.'
  if (ask.state !== 'confirmed') return null
  if (chosen)
    return `${name}’s card now counts you among the people who confirmed ${chosen.name}. ${PRIVATE}`
  return `${currentBrand().full} keeps your Yes, and it counts once ${name} has a capability for this work. ${PRIVATE}`
}

function initialChoice(ask: CapabilityEvidenceAsk): string {
  const suggested = ask.suggested_capability_id
  return suggested && ask.choices.some((choice) => choice.id === suggested) ? suggested : NOT_SURE
}

function EvidenceAsk({
  ask,
  now,
  onHide,
}: {
  ask: CapabilityEvidenceAsk
  now: Date
  onHide: () => void
}) {
  const selectId = useId()
  const queryClient = useQueryClient()
  const [choice, setChoice] = useState(() => initialChoice(ask))
  const [answered, setAnswered] = useState<{
    ask: CapabilityEvidenceAsk
    chosen: CapabilityOut | null
  } | null>(null)
  const chosenOf = (id: string) => ask.choices.find((entry) => entry.id === id) ?? null
  const answer = useMutation({
    mutationFn: (yes: boolean) =>
      yes
        ? capabilitiesApi.confirm(ask.evidence_key, {
            capability_id: choice === NOT_SURE ? null : choice,
          })
        : capabilitiesApi.decline(ask.evidence_key),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (next, yes) => {
      setAnswered({ ask: next, chosen: yes ? chosenOf(choice) : null })
      queryClient.setQueryData(capabilityEvidenceKey(ask.evidence_key), next)
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: CAPABILITIES_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
  })
  const current = answered?.ask ?? ask
  const open = current.state === 'open'
  const busy = answer.isPending
  const holder = current.holder
  const line = evidenceAnsweredLine(current, answered?.chosen ?? null)
  const items = [
    ...ask.choices.map((entry) => ({ value: entry.id, label: entry.name })),
    { value: NOT_SURE, label: 'Not sure' },
  ]
  return (
    <OutcomeView
      mark={
        holder.kind === 'agent' && holder.agent ? (
          <AgentAvatar seed={holder.agent.id} size={64} />
        ) : (
          <InboxMark
            kind="capability_evidence"
            size={44}
            classic={{ size: 64, glyph: 28, radius: 16 }}
          />
        )
      }
      title={`Did ${holderName(holder)} help you?`}
      description={
        <>
          {current.summary}
          <br />
          {holder.kind === 'agent' ? `${firstName(holder.accountable)}’s agent · ` : null}
          <Timestamp value={current.occurred_at} now={now} />
        </>
      }
      actions={
        open ? (
          <>
            <Button variant="primary" disabled={busy} onClick={() => answer.mutate(true)}>
              Yes
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => answer.mutate(false)}>
              Not really
            </Button>
            <Tooltip tooltip="Hide" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-sm"
                aria-label="Hide"
                disabled={busy}
                onClick={onHide}
              >
                <XIcon aria-hidden size={16} />
              </Button>
            </Tooltip>
          </>
        ) : null
      }
      footnote={answer.isError ? humanError(answer.error) : (line ?? undefined)}
    >
      {current.href && <AppLink href={current.href}>See the work</AppLink>}
      {open && ask.choices.length > 0 && (
        <FormGroup>
          <Label htmlFor={selectId}>This is about…</Label>
          <Select
            id={selectId}
            items={items}
            value={choice}
            disabled={busy}
            onValueChange={setChoice}
          />
        </FormGroup>
      )}
    </OutcomeView>
  )
}

export function CapabilityEvidencePanel({
  item,
  evidenceKey,
  now,
  onHide,
}: CapabilityEvidencePanelProps) {
  const ask = useQuery({
    queryKey: capabilityEvidenceKey(evidenceKey),
    queryFn: () => capabilitiesApi.evidence(evidenceKey),
    retry: false,
  })
  if (ask.isPending) return <StateView state="loading" message="Loading the question…" />
  if (ask.isError) {
    if (ask.error instanceof ApiError && (ask.error.status === 404 || ask.error.status === 409))
      return <StateView state="not_found" message="This question is no longer open." />
    return (
      <StateView
        state="failed"
        message="The question couldn’t be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void ask.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  return (
    <EvidenceAsk key={ask.data.evidence_key} ask={ask.data} now={now} onHide={() => onHide(item)} />
  )
}
