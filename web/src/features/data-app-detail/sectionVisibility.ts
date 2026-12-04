import type { DataAppDetail } from './types'

export interface SectionVisibility {
  agents: boolean
  settings: boolean
  jobs: boolean
  tables: boolean
  files: boolean
  alerts: boolean
  appMenu: boolean
}

export const NO_SECTIONS: SectionVisibility = {
  agents: false,
  settings: false,
  jobs: false,
  tables: false,
  files: false,
  alerts: false,
  appMenu: false,
}

export const sectionVisibility = (
  app: Pick<DataAppDetail, 'kind' | 'my_role' | 'is_draft' | 'repo_mode' | 'alerts_available'>,
  {
    canManage,
    agentAccess,
    isAdmin,
  }: { canManage: boolean; agentAccess: boolean; isAdmin: boolean },
): SectionVisibility => {
  const hosted = app.kind === 'hosted'
  const managed = hosted && canManage
  return {
    agents: managed && agentAccess && app.my_role !== 'collaborator' && !app.is_draft,
    settings: managed,
    jobs: managed && !app.is_draft && app.repo_mode === 'internal',
    tables: managed && !app.is_draft,
    files: managed,
    alerts: managed && app.alerts_available === true,
    appMenu: hosted && agentAccess && isAdmin && !app.is_draft,
  }
}
