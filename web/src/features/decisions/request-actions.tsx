import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useState, type ReactNode } from 'react'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { requestNeedsYou } from '../knowledge/decisionGroups'
import { toast } from '../../patterns/toast'
import {
  decideRequestPath,
  REQUESTS_PATH,
  requestErrorText,
  requestPath,
  type DecisionRequest,
  type DecisionRequestFiled,
  type DecisionRequestsClient,
} from './requests'

interface RequestAction {
  label: string
  title: string
  body: string
  tone: 'danger' | 'primary'
  placement: 'primary' | 'menu'
  note?: boolean
  done: string
  leaves?: boolean
  submit: (note: string) => Promise<unknown>
  next?: (result: unknown) => { done: string; to: string } | undefined
}

export function voteAction(
  row: DecisionRequest,
  client: DecisionRequestsClient,
  label = 'I need this too',
): RequestAction {
  return {
    label,
    title: 'Add your vote?',
    body: 'The people who decide see how many asked. You are told when it is decided.',
    tone: 'primary',
    placement: 'menu',
    done: 'Your vote was added.',
    submit: () => client.vote(row.id),
  }
}

export const canVote = (row: DecisionRequest) =>
  row.status === 'open' && !row.voted && !row.can_confirm && !row.can_decide

export function requestActions(
  row: DecisionRequest,
  client: DecisionRequestsClient,
  voteLabel?: string,
): RequestAction[] {
  const acts: RequestAction[] = []
  if (row.can_confirm) {
    acts.push({
      label: 'Confirm and send',
      title: 'Send this request?',
      body: 'Your agent drafted it. Once you confirm, it goes to the people who decide for its domain, or adds your vote to an open request that asks the same.',
      tone: 'primary',
      placement: 'primary',
      done: 'Request sent.',
      submit: () => client.confirm(row.id),
      next: (result) => {
        const filed = result as DecisionRequestFiled
        if (filed.request.id === row.id) return undefined
        return {
          done:
            filed.outcome === 'already_voted'
              ? 'You had already asked for this decision, so the draft was dropped.'
              : 'Someone already asked this. Your vote was added to their request.',
          to: requestPath(filed.request.id),
        }
      },
    })
    acts.push({
      label: 'Discard draft',
      title: 'Discard this draft?',
      body: 'Nobody else has seen it. It is deleted.',
      tone: 'danger',
      placement: 'menu',
      done: 'Draft discarded.',
      leaves: true,
      submit: () => client.discard(row.id),
    })
  }
  if (canVote(row)) acts.push(voteAction(row, client, voteLabel))
  if (row.can_decide) {
    acts.push({
      label: 'Decline',
      title: 'Close this request without a decision?',
      body: 'Say why, for example "no decision needed" or "not ours". Everyone who asked sees your note.',
      tone: 'danger',
      placement: 'menu',
      note: true,
      done: 'Request declined.',
      submit: (note) => client.decline(row.id, note),
    })
  }
  if (row.can_withdraw && !row.pending_decision_id) {
    acts.push({
      label: 'Withdraw',
      title: 'Withdraw this request?',
      body: 'It closes without a decision. Everyone who voted for it sees your note.',
      tone: 'danger',
      placement: 'menu',
      note: true,
      done: 'Request withdrawn.',
      submit: (note) => client.withdraw(row.id, note),
    })
  }
  return acts
}

export interface RequestHeaderActions {
  primaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  dialog: ReactNode
}

export interface RequestActionOptions {
  size?: 'small'
  voteLabel?: string
  userId?: string | null
}

export function useVoteRequest(client: DecisionRequestsClient): {
  vote: (row: DecisionRequest) => void
  dialog: ReactNode
} {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState<RequestAction | null>(null)
  const mutation = useMutation({
    mutationFn: (action: RequestAction) => action.submit(''),
    onSuccess: (_, action) => {
      toast.success(action.done)
      setAsking(null)
    },
    onError: (error: unknown) => toast.error(requestErrorText(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['decision-requests'] }),
  })
  const dialog = (
    <ConfirmAction
      open={asking !== null}
      title={asking?.title ?? ''}
      body={asking?.body}
      confirmLabel={asking?.label ?? ''}
      busyLabel="Saving…"
      busy={mutation.isPending}
      tone="primary"
      onCancel={() => setAsking(null)}
      onConfirm={() => asking && mutation.mutate(asking)}
    />
  )
  return { vote: (row) => setAsking(voteAction(row, client, 'Add your vote')), dialog }
}

export function useRequestActions(
  client: DecisionRequestsClient,
  row: DecisionRequest | undefined,
  options: RequestActionOptions = {},
): RequestHeaderActions {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [asking, setAsking] = useState<RequestAction | null>(null)
  const [note, setNote] = useState('')

  const close = () => {
    setAsking(null)
    setNote('')
  }

  const mutation = useMutation({
    mutationFn: (action: RequestAction) => action.submit(note.trim()),
    onSuccess: (result, action) => {
      const next = action.next?.(result)
      toast.success(next?.done ?? action.done)
      close()
      if (next) void navigate({ to: next.to })
      else if (action.leaves) void navigate({ to: REQUESTS_PATH })
    },
    onError: (error: unknown) => toast.error(requestErrorText(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['decision-requests'] }),
  })

  if (!row) return { dialog: null }

  const open = (action: RequestAction) => {
    setNote('')
    setAsking(action)
  }
  const actions = requestActions(row, client, options.voteLabel)
  const button = (action: RequestAction) => (
    <Button
      type="button"
      variant="primary"
      size={options.size}
      disabled={mutation.isPending}
      onClick={() => open(action)}
    >
      {action.label}
    </Button>
  )
  const routed = requestNeedsYou(row, options.userId ?? null)
  const decide =
    row.can_decide && routed ? (
      <Button
        type="button"
        size={options.size}
        onClick={() => void navigate({ to: decideRequestPath(row.id) })}
      >
        Decide
      </Button>
    ) : undefined
  const primary = actions.find((action) => action.placement === 'primary')
  const menu: OverflowMenuItem[] = actions
    .filter((action) => action.placement === 'menu')
    .map((action) => ({
      label: `${action.label}…`,
      danger: action.tone === 'danger',
      onSelect: () => open(action),
    }))
  if (row.can_decide && !routed) {
    menu.unshift({ label: 'Decide…', href: decideRequestPath(row.id) })
  }

  const dialog = (
    <ConfirmAction
      open={asking !== null}
      title={asking?.title ?? ''}
      body={asking?.body}
      confirmLabel={asking?.label ?? ''}
      busyLabel="Saving…"
      busy={mutation.isPending}
      confirmDisabled={asking?.note === true && note.trim() === ''}
      tone={asking?.tone ?? 'primary'}
      initialFocusId={asking?.note ? 'request-action-note' : undefined}
      onCancel={close}
      onConfirm={() => asking && mutation.mutate(asking)}
    >
      {asking?.note && (
        <FormGroup>
          <Label htmlFor="request-action-note">Note</Label>
          <Textarea
            id="request-action-note"
            value={note}
            onValueChange={setNote}
            maxLength={1000}
            disabled={mutation.isPending}
          />
        </FormGroup>
      )}
    </ConfirmAction>
  )

  return {
    primaryAction: decide ?? (primary ? button(primary) : undefined),
    menu: menu.length > 0 ? menu : undefined,
    dialog,
  }
}
