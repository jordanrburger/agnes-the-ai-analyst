import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { FactList, StatusMark, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { ConsentsSection } from './ConsentsSection'
import { DeputiesSection } from './DeputiesSection'
import { HandoverSection } from './HandoverSection'
import { personLabel, type WorkflowState } from './present'
import type { Role, WorkflowControls } from './useControls'
import type { Viewer, WorkflowShow } from './types'

export function SettingsTab({
  api,
  show,
  state,
  role,
  viewer,
  controls,
}: {
  api: ApiClient
  show: WorkflowShow
  state: WorkflowState
  role: Role
  viewer: Viewer
  controls: WorkflowControls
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
  const anyAction =
    controls.canActivate || controls.canDeactivate || controls.canPause || controls.canResume

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SectionCard
        id="workflow-activation"
        title="Owner and activation"
        description={
          isOwner
            ? 'Only you activate a version, with your own session. Every new version is activated again.'
            : 'Only the owner activates a version.'
        }
        actions={
          anyAction ? (
            <>
              {controls.canDeactivate && (
                <Button type="button" variant="danger" size="small" onClick={controls.deactivate}>
                  Deactivate
                </Button>
              )}
              {controls.canPause && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={controls.busy}
                  onClick={controls.pause}
                >
                  Pause
                </Button>
              )}
              {controls.canResume && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  disabled={controls.busy}
                  onClick={controls.resume}
                >
                  Resume
                </Button>
              )}
              {controls.canActivate && (
                <Button type="button" variant="primary" size="small" onClick={controls.activate}>
                  {`Activate version ${latest}`}
                </Button>
              )}
            </>
          ) : undefined
        }
      >
        <FactList facts={facts} layout="properties" label="Owner and state" />
      </SectionCard>
      <ConsentsSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      <DeputiesSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      {isOwner && <HandoverSection api={api} show={show} />}
    </div>
  )
}
