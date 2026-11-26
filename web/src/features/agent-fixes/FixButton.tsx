import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast, type ToastAction } from '../../patterns/toast'
import { failureText } from '../user-memory/format'
import { agentFixApi, applyFix, refreshAgentData, type FixDeps, type FixOutcome } from './actions'
import type { AgentFix, AgentFixKind } from './model'

const BUSY: Partial<Record<AgentFixKind, string>> = {
  retry: 'Retrying…',
  allow_tool: 'Allowing…',
  sign_in: 'Signing in…',
}

export const ONE_CLICK: ReadonlySet<AgentFixKind> = new Set(['retry', 'allow_tool', 'sign_in'])

export const isOneClick = (fix: AgentFix | null | undefined): fix is AgentFix =>
  !!fix && ONE_CLICK.has(fix.kind)

export interface FixButtonProps {
  api: ApiClient
  fix: AgentFix
  size?: 'small' | 'medium'
  variant?: 'primary' | 'secondary' | 'invisible'
  label?: string
  onResolved?: (outcome: FixOutcome) => void
  onUndone?: () => void
  onFollow?: (href: string) => void
  signIn?: FixDeps['signIn']
}

function follow(href: string) {
  window.location.assign(href)
}

export function FixButton({
  api,
  fix,
  size = 'small',
  variant = 'secondary',
  label,
  onResolved,
  onUndone,
  onFollow = follow,
  signIn,
}: FixButtonProps) {
  const client = useMemo(() => agentFixApi(api), [api])
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(false)
  const refresh = () => void refreshAgentData(queryClient)
  const toastAction = (outcome: FixOutcome): ToastAction | undefined => {
    const { undo, runAgain } = outcome
    if (undo)
      return {
        label: 'Undo',
        onClick: () =>
          void undo()
            .then(() => {
              onUndone?.()
              refresh()
            })
            .catch((error: unknown) => toast(failureText(error), 'error')),
      }
    if (runAgain)
      return {
        label: 'Run again',
        onClick: () =>
          void runAgain()
            .then(() => {
              toast(`Running ${fix.agentName || 'the agent'} again`, 'success')
              refresh()
            })
            .catch((error: unknown) => toast(failureText(error), 'error')),
      }
    return undefined
  }
  const run = async () => {
    setBusy(true)
    try {
      const outcome = await applyFix(fix, { client, signIn })
      if (outcome.resolved) {
        toast(outcome.message ?? 'Done', 'success', { action: toastAction(outcome) })
        refresh()
        onResolved?.(outcome)
      } else if (outcome.follow) {
        onFollow(outcome.follow)
      }
    } catch (error) {
      toast(failureText(error), 'error')
    } finally {
      setBusy(false)
    }
  }
  const text = label ?? fix.label
  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      disabled={busy}
      title={fix.title}
      aria-label={fix.agentName ? `${text}: ${fix.agentName}` : undefined}
      onClick={(event) => {
        event.preventDefault()
        event.stopPropagation()
        void run()
      }}
    >
      {busy ? (BUSY[fix.kind] ?? text) : text}
    </Button>
  )
}
