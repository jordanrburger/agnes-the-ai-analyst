import type { DataAppDetail } from './types'

export interface SectionVisibility {
  agents: boolean
  signals: boolean
  settings: boolean
  jobs: boolean
  tables: boolean
  files: boolean
}

export const NO_SECTIONS: SectionVisibility = {
  agents: false,
  signals: false,
  settings: false,
  jobs: false,
  tables: false,
  files: false,
}

export const sectionVisibility = (
  app: Pick<DataAppDetail, 'kind' | 'my_role' | 'is_draft' | 'repo_mode'>,
  { canManage, agentAccess }: { canManage: boolean; agentAccess: boolean },
): SectionVisibility => {
  const hosted = app.kind === 'hosted'
  const managed = hosted && canManage
  return {
    agents: managed && agentAccess && app.my_role !== 'collaborator' && !app.is_draft,
    signals: hosted && agentAccess && !app.is_draft,
    settings: managed,
    jobs: managed && !app.is_draft && app.repo_mode === 'internal',
    tables: managed && !app.is_draft,
    files: managed,
  }
}
