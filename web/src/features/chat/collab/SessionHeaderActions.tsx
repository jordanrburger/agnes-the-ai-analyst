import { Button } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { Channel } from '../../channels/api'
import { isManager } from '../channel/channelCopy'
import { collabApi } from './collabApi'
import { HarnessUsesPanel } from './HarnessUsesPanel'
import { GuardRailsDialog, InviteDialog } from './SessionDialogs'

type Open = 'invite' | 'rails' | null

export const SessionHeaderActions = ({ api, channel }: { api: ApiClient; channel: Channel }) => {
  const client = useMemo(() => collabApi(api), [api])
  const [open, setOpen] = useState<Open>(null)
  const [usesOpen, setUsesOpen] = useState(false)
  const archived = channel.status === 'archived'
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <Button variant="secondary" size="small" onClick={() => setUsesOpen(true)}>
        Uses of what you lend
      </Button>
      {!archived && (
        <Button variant="secondary" size="small" onClick={() => setOpen('rails')}>
          Your guard rails
        </Button>
      )}
      {!archived && isManager(channel) && (
        <Button variant="secondary" size="small" onClick={() => setOpen('invite')}>
          Invite people
        </Button>
      )}
      {open === 'rails' && (
        <GuardRailsDialog client={client} sessionId={channel.id} onDone={() => setOpen(null)} />
      )}
      {open === 'invite' && (
        <InviteDialog client={client} sessionId={channel.id} onDone={() => setOpen(null)} />
      )}
      <HarnessUsesPanel
        client={client}
        sessionId={channel.id}
        open={usesOpen}
        onOpenChange={setUsesOpen}
      />
    </div>
  )
}
