import { Button } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { OverflowMenu, type OverflowMenuItem } from '../../../patterns'
import type { Channel } from '../../channels/api'
import { isManager } from '../channel/channelCopy'
import { collabApi, useCollaborativeSessionsOn } from './collabApi'
import { HarnessUsesPanel } from './HarnessUsesPanel'
import { GuardRailsDialog, InviteDialog } from './SessionDialogs'

type Open = 'invite' | 'rails' | null

export const SessionHeaderActions = ({ api, channel }: { api: ApiClient; channel: Channel }) => {
  const client = useMemo(() => collabApi(api), [api])
  const [open, setOpen] = useState<Open>(null)
  const [usesOpen, setUsesOpen] = useState(false)
  const enabled = useCollaborativeSessionsOn()
  if (!enabled) return null
  const archived = channel.status === 'archived'
  const menu: OverflowMenuItem[] = [
    { label: 'Uses of what you lend', onSelect: () => setUsesOpen(true) },
    ...(!archived && isManager(channel)
      ? [{ label: 'Invite people', onSelect: () => setOpen('invite') }]
      : []),
  ]
  return (
    <div className="tw:flex tw:items-center tw:gap-2">
      {!archived && (
        <Button variant="secondary" size="small" onClick={() => setOpen('rails')}>
          Your guard rails
        </Button>
      )}
      <OverflowMenu label="More session actions" items={menu} />
      {open === 'rails' && (
        <GuardRailsDialog client={client} sessionId={channel.id} onDone={() => setOpen(null)} />
      )}
      {open === 'invite' && (
        <InviteDialog
          api={api}
          client={client}
          sessionId={channel.id}
          onDone={() => setOpen(null)}
        />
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
