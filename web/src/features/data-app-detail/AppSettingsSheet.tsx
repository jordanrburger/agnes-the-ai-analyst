import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { Button, ButtonInline } from '@keboola/design'
import {
  AppLink,
  FactList,
  Note,
  SideNav,
  SidePanel,
  SidePanelSection,
  Timestamp,
} from '../../patterns'
import { ExternalCode } from '../data-app-code/CodeSection'
import { codePageHref } from '../data-app-code/FullScreenLink'
import { opsTabsFor, type AppOpsTab } from './AppOperations'
import { shortSha, STATE_LABEL } from './deploymentFormat'
import { DescriptionDialog } from './DescriptionDialog'
import { DescriptionLine } from './DescriptionLine'
import { useFormSections } from '../../patterns/FormPage'
import { LeaveGuard, type GuardedLocation } from '../../patterns/leaveGuard'
import { StatusMark } from '../../patterns/StatusMark'
import { appFacts, appState } from './present'
import { asideSections, mainSections } from './sections'
import type { DataAppDetail } from './types'

export const APP_SHEET_SECTIONS = [
  'about',
  'access',
  'data',
  'agents',
  'deploys',
  'variables',
  'runtime',
  'usage',
  'alerts',
  'code',
] as const

export type AppSheetSection = (typeof APP_SHEET_SECTIONS)[number]

const GROUPS: { id: AppSheetSection; label: string; ids: string[] }[] = [
  { id: 'about', label: 'About', ids: ['labels', 'description-override'] },
  { id: 'access', label: 'Access', ids: ['access'] },
  { id: 'data', label: 'Data', ids: ['identity', 'data-tables', 'files'] },
  { id: 'agents', label: 'Agents', ids: ['agents'] },
  { id: 'deploys', label: 'Operations', ids: [] },
  { id: 'variables', label: 'Variables & secrets', ids: ['environment'] },
  { id: 'runtime', label: 'Runtime', ids: ['settings'] },
  { id: 'alerts', label: 'Alerts', ids: ['alerts'] },
]

const LEAVE_COPY = {
  title: 'Leave without saving?',
  body: 'The changes you made in this section will be lost.',
  confirmLabel: 'Leave',
}

function sameSheetPlace(current: GuardedLocation, next: GuardedLocation): boolean {
  const here = current.search as { settings?: unknown; ops?: unknown }
  const there = next.search as { settings?: unknown; ops?: unknown }
  return (
    current.pathname === next.pathname && here.settings === there.settings && here.ops === there.ops
  )
}

function focusOrigin(): HTMLElement | null {
  const active = document.activeElement
  if (!(active instanceof HTMLElement) || active === document.body) return null
  const menu = active.closest('[role="menu"]')
  const trigger = menu?.getAttribute('aria-labelledby')
  if (!menu) return active
  const button = trigger ? document.getElementById(trigger) : null
  return button instanceof HTMLElement ? button : null
}

export function isAppSheetSection(value: unknown): value is AppSheetSection {
  return typeof value === 'string' && (APP_SHEET_SECTIONS as readonly string[]).includes(value)
}

export interface AppSettingsSheetProps {
  api: ApiClient
  app: DataAppDetail
  section: AppSheetSection
  canManage: boolean
  isAdmin: boolean
  isOwner: boolean
  canBindServiceAccount: boolean
  canChat: boolean
  agentAccess: boolean
  instanceName: string
  openShare?: () => void
  onStart?: () => void
  starting?: boolean
  onSection: (section: AppSheetSection) => void
  onOps: (tab: AppOpsTab) => void
  onClose: () => void
}

export function AppSettingsSheet({
  api,
  app,
  section,
  canManage,
  isAdmin,
  isOwner,
  canBindServiceAccount,
  canChat,
  agentAccess,
  instanceName,
  openShare,
  onStart,
  starting = false,
  onSection,
  onOps,
  onClose,
}: AppSettingsSheetProps) {
  const form = useFormSections()
  const [editingDescription, setEditingDescription] = useState(false)
  const [opener] = useState(focusOrigin)
  useEffect(
    () => () => {
      window.setTimeout(() => {
        if (opener?.isConnected) opener.focus()
      }, 0)
    },
    [opener],
  )
  const sections = mainSections(app, {
    api,
    canManage,
    isAdmin,
    canBindServiceAccount,
    form,
    canChat,
    agentAccess,
    openShare,
  })
  const opsTabs = opsTabsFor(app)
  const hosted = app.kind === 'hosted'
  const aside = asideSections(app, {
    api,
    canManage,
    isAdmin,
    isOwner,
    instanceName,
    openShare,
    onIdentity: () => select('data'),
    onAccess: () =>
      groups.some((group) => group.id === 'access') ? select('access') : openShare?.(),
  })
  const groups = GROUPS.map((group) => ({
    ...group,
    label: group.id === 'deploys' && !canManage ? 'Code' : group.label,
    sections: group.ids.flatMap((id) => sections.filter((s) => s.id === id)),
  })).filter(
    (group) =>
      group.id === 'about' || group.sections.length > 0 || (group.id === 'deploys' && hosted),
  )
  const target: AppSheetSection = section === 'usage' || section === 'code' ? 'deploys' : section
  const shown = groups.find((group) => group.id === target) ?? groups[0]
  const state = appState(app)
  const select = (next: string) => {
    if (next === shown?.id) return
    onSection(next as AppSheetSection)
  }
  const title = canManage ? 'Settings' : 'Details'

  const about: ReactNode = (
    <>
      <SidePanelSection title={app.name} end={<StatusMark tone={state.tone} label={state.label} />}>
        <div className="tw:text-sm">
          <DescriptionLine
            app={app}
            canEdit={canManage && hosted && !app.is_draft}
            onEdit={() => setEditingDescription(true)}
          />
        </div>
        {canManage && onStart && app.state === 'stopped' && app.deployed_sha && (
          <Note tone="neutral">
            {`${app.name} is stopped. Start brings back the version that was live. `}
            <ButtonInline type="button" color="link" disabled={starting} onClick={onStart}>
              {starting ? 'Starting…' : 'Start'}
            </ButtonInline>
          </Note>
        )}
        <FactList facts={appFacts(app)} />
      </SidePanelSection>
      {aside.map((block) => (
        <SidePanelSection key={block.id} title={block.title}>
          {block.body}
        </SidePanelSection>
      ))}
    </>
  )

  const opsButton = (tab: AppOpsTab, label: string, primary = false) => (
    <Button
      key={tab}
      type="button"
      variant={primary ? 'primary' : 'secondary'}
      onClick={() => onOps(tab)}
    >
      {label}
    </Button>
  )
  const last = app.last_deployment ?? null
  const deploys: ReactNode = (
    <SidePanelSection
      title={canManage ? 'Operations' : 'Code'}
      description={
        canManage
          ? 'Versions, logs, jobs, usage and code open full width in place of the app.'
          : "Browse the app's files."
      }
    >
      {canManage && (
        <FactList
          facts={[
            {
              label: 'Live version',
              value: app.deployed_sha ? <code>{shortSha(app.deployed_sha)}</code> : 'None yet',
            },
            ...(last
              ? [
                  {
                    label: 'Last deploy',
                    value: (
                      <span className={last.state === 'failed' ? 'tw:text-warning' : undefined}>
                        {`${STATE_LABEL[last.state] ?? last.state} · `}
                        <Timestamp value={last.finished_at ?? app.last_deploy_at ?? null} />
                      </span>
                    ),
                  },
                ]
              : []),
          ]}
        />
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        {canManage && opsButton('deployments', 'Deployments', true)}
        {canManage && opsButton('logs', 'Logs')}
        {canManage && opsTabs.includes('jobs') && opsButton('jobs', 'Jobs')}
        {canManage && opsTabs.includes('usage') && opsButton('usage', 'Usage & cost')}
        {app.repo_mode !== 'external' && (
          <Button asChild variant="secondary">
            <AppLink href={codePageHref(app.slug, '')}>Code</AppLink>
          </Button>
        )}
      </div>
      {app.repo_mode === 'external' && <ExternalCode app={app} />}
    </SidePanelSection>
  )

  return (
    <SidePanel
      open
      size="wide"
      title={title}
      subtitle={app.name}
      onOpenChange={(open) => !open && onClose()}
    >
      <div className={groups.length > 1 ? 'settings-sheet' : undefined}>
        <div className="settings-sheet__nav" hidden={groups.length < 2}>
          <SideNav
            title={title}
            label="Sections"
            items={groups.map(({ id, label }) => ({ id, label }))}
            current={shown?.id ?? 'about'}
            onSelect={select}
          />
        </div>
        <div className="settings-sheet__pane" key={shown?.id}>
          {shown?.id === 'about' && about}
          {shown?.id === 'deploys' && deploys}
          {shown?.sections.map((s) => (
            <div key={s.id} id={`sheet-${s.id}`}>
              <SidePanelSection title={s.title} description={s.meta} end={s.actions}>
                {s.body}
              </SidePanelSection>
            </div>
          ))}
        </div>
      </div>
      <LeaveGuard dirty={form.dirty} allows={sameSheetPlace} copy={LEAVE_COPY} />
      {editingDescription && (
        <DescriptionDialog
          api={api}
          app={app}
          open={editingDescription}
          onClose={() => setEditingDescription(false)}
        />
      )}
    </SidePanel>
  )
}
