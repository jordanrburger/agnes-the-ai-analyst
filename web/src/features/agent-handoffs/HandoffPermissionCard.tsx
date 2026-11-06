import { Button, ButtonInline, ChatNotice } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { handoffKeys, type HandoffPermission, type HandoffsApi } from './api'
import { permissionOutcome } from './chainStatus'

const DECIDE_FAILED = 'Couldn’t save your answer. Try again.'
const ONCE_NOTE = 'You decide once; after that these two agents work together on their own.'

export const HandoffPermissionCard = ({
  handoffId,
  permission,
  api,
}: {
  handoffId: string
  permission: HandoffPermission
  api: HandoffsApi
}) => {
  const queryClient = useQueryClient()
  const [state, setState] = useState(permission.state)
  useEffect(() => setState(permission.state), [permission.state])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const open = state === 'awaiting_permission'
  const decide = (allow: boolean) => {
    setBusy(true)
    setError('')
    ;(allow ? api.allow(handoffId) : api.deny(handoffId)).then(
      (outcome) => {
        setBusy(false)
        setState(outcome.state)
        void queryClient.invalidateQueries({ queryKey: handoffKeys.all })
      },
      () => {
        setBusy(false)
        setError(DECIDE_FAILED)
      },
    )
  }
  return (
    <ChatNotice tone={open ? 'warn' : 'info'}>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <span>{permissionOutcome(state, permission.from_agent, permission.to_agent)}</span>
        {open && <span>{ONCE_NOTE}</span>}
        {open && (
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button size="small" onClick={() => decide(true)} disabled={busy}>
              Allow
            </Button>
            <ButtonInline color="link" onClick={() => decide(false)} disabled={busy}>
              Don’t allow
            </ButtonInline>
          </div>
        )}
        {error && <span role="status">{error}</span>}
      </div>
    </ChatNotice>
  )
}
