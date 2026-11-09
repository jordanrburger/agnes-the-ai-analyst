import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { FactList, Note, StateView } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import { channelKeys } from '../channel/channelApi'
import {
  EMPTY_SCOPE,
  collabApi,
  collabKeys,
  useCollaborativeSessionsOn,
  type CollabClient,
  type HarnessScope,
  type MyInvitation,
} from './collabApi'
import { CONSENT_LABEL, collabErrorText } from './collabCopy'
import { ConsentTick, GuardRailsField, ScopePicker } from './LendFields'

const InvitationForm = ({
  client,
  invitation,
  sharingRules,
  onJoined,
  onLeave,
}: {
  client: CollabClient
  invitation: MyInvitation
  sharingRules?: string | null
  onJoined: () => void
  onLeave: () => void
}) => {
  const [rails, setRails] = useState(sharingRules ?? invitation.drafted_guard_rails ?? '')
  const [scope, setScope] = useState<HarnessScope>(EMPTY_SCOPE)
  const [consent, setConsent] = useState(false)
  const accept = useMutation({
    mutationFn: () => client.accept(invitation.session_id, invitation.id, rails, scope),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: onJoined,
  })
  const decline = useMutation({
    mutationFn: () => client.decline(invitation.session_id, invitation.id),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: onLeave,
  })
  const busy = accept.isPending || decline.isPending
  const error = accept.error ?? decline.error
  return (
    <SectionCard
      id="collab-invitation"
      title={`Join «${invitation.title}»`}
      description={`${invitation.invited_by?.name || 'Someone'} invited you to work in this Collaborative Session.`}
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <FactList
          facts={[
            { label: 'Goal', value: invitation.goal || invitation.title },
            ...(invitation.message ? [{ label: 'Their note', value: invitation.message }] : []),
          ]}
        />
        <ScopePicker client={client} scope={scope} disabled={busy} onChange={setScope} />
        <GuardRailsField
          id="collab-accept-rails"
          value={rails}
          disabled={busy}
          onChange={setRails}
        />
        <ConsentTick
          checked={consent}
          disabled={busy}
          onChange={setConsent}
          text={invitation.consent_text || CONSENT_LABEL}
        />
        {error && (
          <Note tone="danger">{collabErrorText(error, 'That did not work. Try again.')}</Note>
        )}
        <div className="tw:flex tw:gap-2">
          <Button
            disabled={busy}
            disabledReason={
              !rails.trim()
                ? 'Write your guard rails first.'
                : !consent
                  ? 'Tick the consent first.'
                  : undefined
            }
            onClick={() => accept.mutate()}
          >
            {accept.isPending ? 'Joining…' : 'Accept and join'}
          </Button>
          <Button variant="secondary" disabled={busy} onClick={() => decline.mutate()}>
            Decline
          </Button>
        </div>
      </div>
    </SectionCard>
  )
}

export const InvitationView = ({
  api,
  channelId,
  fallback,
  onLeave,
}: {
  api: ApiClient
  channelId: string
  fallback: ReactNode
  onLeave: () => void
}) => {
  const client = useMemo(() => collabApi(api), [api])
  const queryClient = useQueryClient()
  const enabled = useCollaborativeSessionsOn()
  const list = useQuery({
    queryKey: collabKeys.list,
    queryFn: client.list,
    enabled,
    retry: false,
    meta: { errorShownInline: true },
  })
  if (!enabled) return <>{fallback}</>
  if (list.isPending) return <StateView state="loading" message="Loading your invitation" />
  const invitation = list.data?.invitations.find((i) => i.session_id === channelId)
  if (!invitation) return <>{fallback}</>
  return (
    <InvitationForm
      client={client}
      invitation={invitation}
      sharingRules={list.data?.my_sharing_rules}
      onLeave={onLeave}
      onJoined={() => {
        void queryClient.invalidateQueries({ queryKey: collabKeys.list })
        void queryClient.invalidateQueries({ queryKey: channelKeys.channel(channelId) })
        void queryClient.invalidateQueries({ queryKey: channelKeys.threadsOf(channelId) })
      }}
    />
  )
}
