import type { ApiClient } from '../../api/client'
import { FactList, StatusMark, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { ConsentsSection } from './ConsentsSection'
import { DeputiesSection } from './DeputiesSection'
import { EventWebhookSection } from './EventWebhookSection'
import { HandoverSection } from './HandoverSection'
import { JobGrantSection } from './JobGrantSection'
import { WebhookTriggerSection } from './WebhookTriggerSection'
import { personLabel, type WorkflowState } from './present'
import { mayOperate, type Role } from './useControls'
import type { Viewer, WorkflowShow } from './types'

export function SettingsTab({
  api,
  show,
  state,
  role,
  viewer,
}: {
  api: ApiClient
  show: WorkflowShow
  state: WorkflowState
  role: Role
  viewer: Viewer
}) {
  const isOwner = role === 'owner'
  const latest = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const facts: Fact[] = [
    {
      label: 'Owner',
      value: show.owner_user_id
        ? personLabel(show.owner_name, show.owner_email, show.owner_user_id, viewer)
        : 'Nobody yet',
    },
    { label: 'State', value: <StatusMark {...state} /> },
    {
      label: 'Active version',
      value: show.active_version ? `Version ${show.active_version}` : 'None',
    },
    { label: 'Latest saved', value: latest ? `Version ${latest}` : 'None' },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SectionCard
        id="workflow-activation"
        title="Owner and state"
        description={
          show.instance
            ? 'It runs as Agnes. Admins activate a version, and every new version is activated again.'
            : isOwner
              ? 'Only you activate a version, with your own session. Every new version is activated again.'
              : 'Only the owner activates a version.'
        }
      >
        <FactList facts={facts} layout="properties" label="Owner and state" />
      </SectionCard>
      {show.instance ? (
        <JobGrantSection
          api={api}
          show={show}
          viewer={viewer}
          canGrant={mayOperate(show, role, 'grant_job')}
        />
      ) : null}
      {show.instance ? null : (
        <ConsentsSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      )}
      <DeputiesSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      {isOwner && <WebhookTriggerSection api={api} show={show} />}
      {isOwner && <EventWebhookSection api={api} show={show} />}
      {isOwner && <HandoverSection api={api} show={show} />}
    </div>
  )
}
