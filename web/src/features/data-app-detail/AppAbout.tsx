import { Button, ButtonInline } from '@keboola/design'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { FactList, InfoTip, Note, SidePanelSection, Timestamp, type Fact } from '../../patterns'
import { SettingGroup, SettingRow } from '../../patterns/SettingRow'
import { StatusMark } from '../../patterns/StatusMark'
import { ownerNameOf, readsAs, whatYouSee } from './accessWords'
import { collaboratorLabel, useCollaborators } from './collaborators'
import { shortSha } from './deploymentFormat'
import { DescriptionLine } from './DescriptionLine'
import { IDENTITY_COPY, identityKind } from './identityCopy'
import { appFacts, appState } from './present'
import { checkOf, identityNote, reachText, ROLE_LABELS } from './sections'
import type { DataAppDetail } from './types'

export interface AppAboutProps {
  api: ApiClient
  app: DataAppDetail
  canManage: boolean
  isAdmin: boolean
  isOwner: boolean
  instanceName: string
  openShare?: () => void
  onAccess: () => void
  onIdentity: () => void
  onEditDescription: () => void
  onStart?: () => void
  starting: boolean
  onLogs?: () => void
}

function Value({ children }: { children: ReactNode }) {
  return <span className="tw:text-foreground">{children}</span>
}

function action(label: string, onClick: () => void, ariaLabel?: string) {
  return () => (
    <Button type="button" variant="secondary" size="small" onClick={onClick} aria-label={ariaLabel}>
      {label}
    </Button>
  )
}

const NO_CONTROL = () => null

export function AppAbout({
  api,
  app,
  canManage,
  isAdmin,
  isOwner,
  instanceName,
  openShare,
  onAccess,
  onIdentity,
  onEditDescription,
  onStart,
  starting,
  onLogs,
}: AppAboutProps) {
  const hosted = app.kind === 'hosted'
  const state = appState(app)
  const check = checkOf(app)
  const startable = canManage && onStart && app.state === 'stopped' && Boolean(app.deployed_sha)
  // A running hosted app's check only repeats the status word next to it.
  const checkLine = check.tone === 'neutral' && !(hosted && app.state === 'running')
  const collaborators = useCollaborators(api, app.slug, canManage)
  const names = (collaborators.data?.collaborators ?? []).map(collaboratorLabel)
  const canChangeIdentity = canManage && app.my_role !== 'collaborator'
  const role = ROLE_LABELS[app.my_role ?? (isOwner ? 'owner' : isAdmin ? 'admin' : 'viewer')]

  const all = appFacts(app)
  const url = all.find((fact) => fact.label === 'URL')
  const base = all.filter((fact) => fact !== url)
  const facts: Fact[] = [
    ...base.slice(0, 1),
    { label: 'Your role', value: role },
    ...base.slice(1),
    ...(hosted
      ? [
          {
            label: 'Live version',
            value: app.deployed_sha ? <code>{shortSha(app.deployed_sha)}</code> : 'None yet',
          },
        ]
      : []),
    { label: 'Updated', value: <Timestamp value={app.updated_at} /> },
    ...(url ? [url] : []),
  ]

  return (
    <>
      <div className="app-about__summary tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1">
          <StatusMark tone={state.tone} label={state.label} size="md" glyph />
          {checkLine && <span className="tw:text-sm tw:text-muted-foreground">{check.text}</span>}
        </div>
        <div className="tw:text-sm">
          <DescriptionLine
            app={app}
            canEdit={canManage && hosted && !app.is_draft}
            onEdit={onEditDescription}
          />
        </div>
        {startable ? (
          <Note tone="neutral">
            Nobody can open it until it is started again. Start brings back the version that was
            live.
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={starting}
              onClick={onStart}
            >
              {starting ? 'Starting…' : 'Start'}
            </Button>
          </Note>
        ) : (
          check.tone === 'warn' && (
            <Note tone="warn">
              {check.text}
              {onLogs && ' '}
              {onLogs && (
                <ButtonInline type="button" color="link" onClick={onLogs}>
                  View logs
                </ButtonInline>
              )}
            </Note>
          )
        )}
      </div>

      <SidePanelSection title="Who sees what">
        <SettingGroup>
          <SettingRow
            label="Who can open it"
            description={
              <>
                <Value>{reachText(app, instanceName)}</Value>
                {canManage && app.visibility === 'private' && ' · Not shared with any group yet.'}
              </>
            }
            control={canManage && openShare ? action('Change sharing', openShare) : NO_CONTROL}
          />
          {canManage && (
            <SettingRow
              label="Who can change it"
              description={
                names.length > 0 ? (
                  <span className="tw:wrap-anywhere">
                    <Value>{names.join(', ')}</Value>
                  </span>
                ) : collaborators.isError ? (
                  "Couldn't load who can change it. People & access lists everyone."
                ) : collaborators.isPending ? (
                  'Loading…'
                ) : (
                  'No collaborators yet.'
                )
              }
              control={action('See everyone', onAccess, 'See everyone in People & access')}
            />
          )}
          {hosted && (
            <SettingRow
              label="Data"
              description={
                <>
                  <Value>
                    {(canManage ? readsAs : whatYouSee)({
                      dataIdentity: app.data_identity,
                      isOwner,
                      ownerName: ownerNameOf(app),
                      serviceAccountName: app.service_account?.name ?? null,
                      serviceAccountActive: app.service_account?.active ?? null,
                    })}
                  </Value>
                  {canChangeIdentity ? (
                    <span className="tw:ml-0.5">
                      <InfoTip label="What does this mean?">
                        {IDENTITY_COPY[identityKind(app.data_identity)].long}
                      </InfoTip>
                    </span>
                  ) : (
                    <span className="tw:block">{identityNote(app)}</span>
                  )}
                </>
              }
              control={
                canChangeIdentity
                  ? action('Change data access', onIdentity, 'Change who the data is read as')
                  : NO_CONTROL
              }
            />
          )}
        </SettingGroup>
      </SidePanelSection>

      <SidePanelSection title={canManage ? 'Details' : 'About this app'}>
        <FactList facts={facts} />
      </SidePanelSection>
    </>
  )
}
