import { Button, FormGroup, Label, TextInput, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { DecisionsClient } from './api'
import { newDecisionPath, type Decision } from './types'

export interface DecisionAction {
  label: string
  title: string
  body: string
  tone: 'danger' | 'primary'
  placement: 'primary' | 'secondary' | 'menu'
  input?: { kind: 'text'; label: 'Note' | 'Reason' } | { kind: 'date'; label: 'Next review by' }
  done: string
  submit: (value: string) => Promise<Decision>
}

const ERROR_TEXT: Record<string, string> = {
  not_the_decider: 'Only the person this decision is recorded for can confirm it.',
  not_a_party: 'Only the decider or the person who recorded this decision can do that.',
  decision_rights_required:
    'You do not hold decision rights for the chosen domain (organization-wide decisions need an admin).',
  not_pending: 'This decision is no longer waiting for confirmation.',
  not_active: 'This decision is no longer binding.',
  predecessor_not_active:
    'The decision this one replaces is no longer binding, so this one was not confirmed.',
  successor_exists: 'Another decision already replaces this one.',
  decision_not_found: 'This decision does not exist or you cannot see it.',
  unknown_domain: 'That domain no longer exists. Pick another one.',
  unknown_decider: 'No active person has that user id.',
  decider_lacks_decision_rights:
    'The person you named does not hold decision rights for this decision’s domain.',
}

const FALLBACK_ERROR = 'Could not complete that action.'

export function errorText(error: unknown): string {
  if (!(error instanceof ApiError)) return FALLBACK_ERROR
  const detail = error.detail
  const code =
    detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : undefined
  return (code && ERROR_TEXT[code]) || FALLBACK_ERROR
}

function today(): string {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

export function decisionActions(
  row: Decision,
  userId: string | null,
  client: DecisionsClient,
): DecisionAction[] {
  if (!userId) return []
  const acts: DecisionAction[] = []
  const pending = row.status === 'pending'
  if (pending && row.can_confirm) {
    acts.push({
      label: 'Confirm',
      title: 'Confirm this decision?',
      body: 'Once confirmed, the decision is binding and every agent follows it.',
      tone: 'primary',
      placement: 'primary',
      done: 'Decision confirmed. It is binding now.',
      submit: () => client.confirm(row.id),
    })
  }
  if (pending && row.decided_by_user_id === userId) {
    acts.push({
      label: 'Reject',
      title: 'Reject this decision?',
      body: 'It stays on record as rejected and never binds. The person who recorded it sees your note.',
      tone: 'danger',
      placement: 'menu',
      input: { kind: 'text', label: 'Note' },
      done: 'Decision rejected.',
      submit: (text) => client.reject(row.id, text),
    })
  }
  if (pending && row.recorded_by === userId && row.decided_by_user_id !== userId) {
    acts.push({
      label: 'Withdraw',
      title: 'Withdraw this decision?',
      body: 'It stays on record as withdrawn and never binds. The decider sees your note.',
      tone: 'danger',
      placement: 'menu',
      input: { kind: 'text', label: 'Note' },
      done: 'Decision withdrawn.',
      submit: (text) => client.reject(row.id, text),
    })
  }
  if (row.status === 'active' && row.can_manage) {
    acts.push({
      label: 'Reaffirm',
      title: 'Reaffirm this decision?',
      body: 'It stays binding. Pick when it should be reviewed next, or leave the date empty for no review date.',
      tone: 'primary',
      placement: 'secondary',
      input: { kind: 'date', label: 'Next review by' },
      done: 'Decision reaffirmed.',
      submit: (date) => client.reaffirm(row.id, date || null),
    })
    acts.push({
      label: 'Retire',
      title: 'Retire this decision?',
      body: 'It stops binding at once and no agent follows it any more. It stays on record as retired.',
      tone: 'danger',
      placement: 'menu',
      input: { kind: 'text', label: 'Reason' },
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
  const [asking, setAsking] = useState<DecisionAction | null>(null)
  const [value, setValue] = useState('')

  const close = () => {
    setAsking(null)
    setValue('')
  }

  const mutation = useMutation({
    mutationFn: (action: DecisionAction) => action.submit(value.trim()),
    onSuccess: (_, action) => {
      toast.success(action.done)
      close()
    },
    onError: (error: unknown) => toast.error(errorText(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['decisions'] }),
  })

  if (!row) return { dialog: null }

  const open = (action: DecisionAction) => {
    setValue('')
    setAsking(action)
  }
  const actions = decisionActions(row, userId, client)
  const button = (action: DecisionAction) => (
    <Button
      type="button"
      variant={action.placement === 'primary' ? 'primary' : 'secondary'}
      disabled={mutation.isPending}
      onClick={() => open(action)}
    >
      {action.label}
    </Button>
  )
  const primary = actions.find((action) => action.placement === 'primary')
  const secondary = actions.find((action) => action.placement === 'secondary')
  const menu: OverflowMenuItem[] = [
    ...(row.status === 'active' && row.can_manage
      ? [{ label: 'Supersede…', href: newDecisionPath(row.id) }]
      : []),
    ...actions
      .filter((action) => action.placement === 'menu')
      .map((action) => ({
        label: `${action.label}…`,
        danger: action.tone === 'danger',
        onSelect: () => open(action),
      })),
  ]

  const input = asking?.input
  const dialog = (
    <ConfirmAction
      open={asking !== null}
      title={asking?.title ?? ''}
      body={asking?.body}
      confirmLabel={asking?.label ?? ''}
      busyLabel="Saving…"
      busy={mutation.isPending}
      confirmDisabled={input?.kind === 'text' && value.trim() === ''}
      tone={asking?.tone ?? 'primary'}
      initialFocusId={input ? 'decision-action-input' : undefined}
      onCancel={close}
      onConfirm={() => asking && mutation.mutate(asking)}
    >
      {input?.kind === 'text' && (
        <FormGroup>
          <Label htmlFor="decision-action-input">{input.label}</Label>
          <Textarea
            id="decision-action-input"
            value={value}
            onValueChange={setValue}
            maxLength={1000}
            disabled={mutation.isPending}
          />
        </FormGroup>
      )}
      {input?.kind === 'date' && (
        <FormGroup>
          <Label htmlFor="decision-action-input">{input.label}</Label>
          <TextInput
            id="decision-action-input"
            type="date"
            min={today()}
            value={value}
            onValueChange={setValue}
            disabled={mutation.isPending}
          />
        </FormGroup>
      )}
    </ConfirmAction>
  )

  return {
    primaryAction: primary ? button(primary) : undefined,
    secondaryAction: secondary ? button(secondary) : undefined,
    menu: menu.length > 0 ? menu : undefined,
    dialog,
  }
}
