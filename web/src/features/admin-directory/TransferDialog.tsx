import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, DialogShell, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { firstName, personName, type OrphanAgent, type OrphanCandidate } from '../people/model'
import { QuickFilterRows } from '../people/QuickFilter'
import { orphansKey, transferFailure, type AdminDirectoryApi } from './api'

export const TRANSFER_SENTENCE =
  'Each agent is transferred on its own. It keeps its configuration, schedules, memories and the groups it is shared with, its run history moves to the new owner, and from then on it reaches only what the new owner can. Its live agent tokens are revoked and its webhooks removed.'

const ROLE_WORDS: Record<OrphanCandidate['role'], string> = {
  backup: 'Backup',
  manager: 'Owner’s manager',
}

export function candidateLabel(candidate: OrphanCandidate): string {
  return `${ROLE_WORDS[candidate.role]} · ${personName(candidate.person)}`
}

type Outcome = { ok: true; owner: string } | { ok: false; message: string }

const AGENTS = { one: 'agent', other: 'agents' }

function rowText(row: OrphanAgent): string[] {
  return [
    row.agent.name,
    personName(row.owner),
    row.owner.email,
    ...row.candidates.map((candidate) => personName(candidate.person)),
  ]
}

function candidateItems(row: OrphanAgent) {
  return row.candidates.flatMap((candidate) =>
    candidate.person.user_id
      ? [{ value: candidate.person.user_id, label: candidateLabel(candidate) }]
      : [],
  )
}

function firstChoices(rows: readonly OrphanAgent[]): Record<string, string> {
  return Object.fromEntries(
    rows.flatMap((row) => {
      const first = candidateItems(row)[0]
      return first ? [[row.agent.id, first.value]] : []
    }),
  )
}

export interface TransferDialogProps {
  client: AdminDirectoryApi
  open: boolean
  rows: readonly OrphanAgent[]
  onClose: () => void
}

export function TransferDialog({ client, open, rows, onClose }: TransferDialogProps) {
  const queryClient = useQueryClient()
  const [shown] = useState<readonly OrphanAgent[]>(() => rows)
  const [choices, setChoices] = useState<Record<string, string>>(() => firstChoices(rows))
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({})

  const waiting = shown.filter((row) => !outcomes[row.agent.id]?.ok && choices[row.agent.id])

  const run = useMutation({
    meta: { errorShownInline: true },
    mutationFn: async () => {
      const next: Record<string, Outcome> = {}
      for (const row of waiting) {
        const ownerId = choices[row.agent.id]
        if (!ownerId) continue
        const candidate = row.candidates.find((c) => c.person.user_id === ownerId)
        try {
          await client.transfer(row.agent.id, ownerId)
          next[row.agent.id] = { ok: true, owner: candidate ? personName(candidate.person) : '' }
        } catch (error) {
          next[row.agent.id] = { ok: false, message: transferFailure(error) }
        }
        setOutcomes((current) => ({ ...current, [row.agent.id]: next[row.agent.id]! }))
      }
      return next
    },
    onSuccess: (next) => {
      void queryClient.invalidateQueries({ queryKey: orphansKey })
      const done = Object.values(next).filter((o) => o.ok).length
      if (done > 0)
        toast.success(`Transferred ${pluralize(done, 'agent')}. Each new owner gets an Inbox note.`)
      const left = shown.some((row) => !next[row.agent.id]?.ok && !outcomes[row.agent.id]?.ok)
      if (!left) onClose()
    },
  })

  const label = waiting.length > 1 ? `Transfer ${pluralize(waiting.length, 'agent')}` : 'Transfer'
  return (
    <DialogShell
      open={open}
      size="large"
      title="Transfer agents without an active owner"
      body={TRANSFER_SENTENCE}
      onDismiss={() => {
        if (!run.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={run.isPending} onClick={onClose}>
            {Object.values(outcomes).some((o) => o.ok) ? 'Close' : 'Cancel'}
          </Button>
          {(waiting.length > 0 || run.isPending) && (
            <Button type="button" disabled={run.isPending} onClick={() => run.mutate()}>
              {run.isPending ? 'Transferring…' : label}
            </Button>
          )}
        </>
      }
    >
      <QuickFilterRows
        rows={shown}
        noun={AGENTS}
        searchText={rowText}
        nothingFound="No agent matches your search. The choices you made stay as they are."
      >
        {(visible) =>
          visible.map((row) => {
            const id = `adm-dir-transfer-${row.agent.id}`
            const outcome = outcomes[row.agent.id]
            const items = candidateItems(row)
            const owner = (
              <>
                {`${firstName(row.owner)}’s, deactivated `}
                <Timestamp value={row.owner_deactivated_at} />
              </>
            )
            if (outcome?.ok)
              return (
                <FormGroup key={row.agent.id}>
                  <Label>{row.agent.name}</Label>
                  <FormGroup.Help>{`Transferred to ${outcome.owner}.`}</FormGroup.Help>
                </FormGroup>
              )
            return (
              <FormGroup key={row.agent.id} state={outcome ? 'error' : 'default'}>
                <Label htmlFor={items.length > 0 ? id : undefined}>{row.agent.name}</Label>
                <FormGroup.Help>{owner}</FormGroup.Help>
                {items.length > 0 ? (
                  <Select
                    id={id}
                    items={items}
                    value={choices[row.agent.id] ?? items[0]!.value}
                    disabled={run.isPending}
                    onValueChange={(value) =>
                      value && setChoices((current) => ({ ...current, [row.agent.id]: value }))
                    }
                  />
                ) : (
                  <FormGroup.Help>
                    No backup or owner’s manager with an active account.{' '}
                    <AppLink href={`/admin/agents#agent-${row.agent.id}`}>
                      Pick an owner on Admin → Agents
                    </AppLink>
                  </FormGroup.Help>
                )}
                {outcome && !outcome.ok && (
                  <FormGroup.Error role="alert">
                    {`${row.agent.name} was not transferred: ${outcome.message} `}
                    <AppLink href={`/admin/agents#agent-${row.agent.id}`}>
                      Pick an owner on Admin → Agents
                    </AppLink>
                  </FormGroup.Error>
                )}
              </FormGroup>
            )
          })
        }
      </QuickFilterRows>
    </DialogShell>
  )
}
