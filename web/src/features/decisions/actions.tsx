import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { DecisionsClient } from './api'
import type { Decision } from './types'

export type DecisionAction =
  | {
      kind: 'run'
      label: string
      emphasis: 'primary' | 'secondary'
      done: string
      run: () => Promise<Decision>
    }
  | {
      kind: 'ask'
      label: string
      title: string
      body: string
      prompt: 'Note' | 'Reason'
      done: string
      submit: (text: string) => Promise<Decision>
    }

type AskAction = Extract<DecisionAction, { kind: 'ask' }>

const ERROR_TEXT: Record<string, string> = {
  not_the_decider: 'Only the person this decision is recorded for can confirm it.',
  not_a_party: 'Only the decider or the person who recorded this decision can do that.',
  decision_rights_required: 'You do not hold decision rights for this decision’s domain.',
  not_pending: 'This decision is no longer waiting for confirmation.',
  not_active: 'This decision is no longer binding.',
  predecessor_not_active:
    'The decision this one replaces is no longer binding, so this one was not confirmed.',
  successor_exists: 'Another decision already replaces this one.',
  decision_not_found: 'This decision does not exist or you cannot see it.',
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    const code =
      detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : undefined
    if (code) return ERROR_TEXT[code] ?? code
  }
  return error instanceof Error ? error.message : String(error)
}

export function decisionActions(
  row: Decision,
  userId: string | null,
  client: DecisionsClient,
): DecisionAction[] {
  if (!userId) return []
  const acts: DecisionAction[] = []
  const pending = row.status === 'pending'
  if (pending && row.decided_by_user_id === userId) {
    acts.push({
      kind: 'run',
      label: 'Confirm',
      emphasis: 'primary',
      done: 'Decision confirmed. It is binding now.',
      run: () => client.confirm(row.id),
    })
    acts.push({
      kind: 'ask',
      label: 'Reject',
      title: 'Reject this decision?',
      body: 'It stays on record as rejected and never binds. The person who recorded it sees your note.',
      prompt: 'Note',
      done: 'Decision rejected.',
      submit: (text) => client.reject(row.id, text),
    })
  }
  if (pending && row.recorded_by === userId && row.decided_by_user_id !== userId) {
    acts.push({
      kind: 'ask',
      label: 'Withdraw',
      title: 'Withdraw this decision?',
      body: 'It stays on record as withdrawn and never binds. The decider sees your note.',
      prompt: 'Note',
      done: 'Decision withdrawn.',
      submit: (text) => client.reject(row.id, text),
    })
  }
  if (row.status === 'active') {
    acts.push({
      kind: 'run',
      label: 'Reaffirm',
      emphasis: 'secondary',
      done: 'Decision reaffirmed.',
      run: () => client.reaffirm(row.id, row.review_by ?? null),
    })
    acts.push({
      kind: 'ask',
      label: 'Retire',
      title: 'Retire this decision?',
      body: 'It stops binding at once and no agent follows it any more. It stays on record as retired.',
      prompt: 'Reason',
      done: 'Decision retired.',
      submit: (text) => client.retire(row.id, text),
    })
  }
  return acts
}

export interface DecisionHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  dialog: ReactNode
}

export function useDecisionActions(
  client: DecisionsClient,
  row: Decision | undefined,
  userId: string | null,
): DecisionHeaderActions {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState<AskAction | null>(null)
  const [text, setText] = useState('')

  const mutation = useMutation({
    mutationFn: (action: DecisionAction) =>
      action.kind === 'run' ? action.run() : action.submit(text.trim()),
    onSuccess: (_, action) => {
      toast.success(action.done)
      setAsking(null)
      setText('')
    },
    onError: (error: unknown) => toast.error(errorText(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['decisions'] }),
  })

  if (!row) return { dialog: null }

  const actions = decisionActions(row, userId, client)
  const button = (action: DecisionAction) => (
    <Button
      type="button"
      variant={action.kind === 'run' ? action.emphasis : 'secondary'}
      disabled={mutation.isPending}
      onClick={() => mutation.mutate(action)}
    >
      {action.label}
    </Button>
  )
  const runs = actions.filter((action) => action.kind === 'run')
  const primary = runs.find((action) => action.emphasis === 'primary')
  const secondary = runs.find((action) => action.emphasis === 'secondary')
  const menu: OverflowMenuItem[] = actions
    .filter((action): action is AskAction => action.kind === 'ask')
    .map((action) => ({
      label: `${action.label}…`,
      danger: true,
      onSelect: () => {
        setText('')
        setAsking(action)
      },
    }))

  const close = () => {
    setAsking(null)
    setText('')
  }

  const dialog = (
    <ConfirmAction
      open={asking !== null}
      title={asking?.title ?? ''}
      body={asking?.body}
      confirmLabel={asking?.label ?? ''}
      busyLabel="Saving…"
      busy={mutation.isPending}
      confirmDisabled={text.trim() === ''}
      tone="danger"
      initialFocusId="decision-action-text"
      onCancel={close}
      onConfirm={() => asking && mutation.mutate(asking)}
    >
      <FormGroup>
        <Label htmlFor="decision-action-text">{asking?.prompt ?? 'Note'}</Label>
        <Textarea
          id="decision-action-text"
          value={text}
          onValueChange={setText}
          maxLength={1000}
          disabled={mutation.isPending}
        />
      </FormGroup>
    </ConfirmAction>
  )

  return {
    primaryAction: primary ? button(primary) : undefined,
    secondaryAction: secondary ? button(secondary) : undefined,
    menu: menu.length > 0 ? menu : undefined,
    dialog,
  }
}
