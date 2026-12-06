export interface SharedList {
  name: string
  kind: 'component' | 'hook'
  export: string
  module: string
  user: string
  admin: string
}

export const SHARED_LISTS: SharedList[] = [
  {
    name: 'workflows',
    kind: 'component',
    export: 'WorkflowsList',
    module: 'features/workflows/WorkflowsList',
    user: 'workflows/index.tsx',
    admin: 'admin/service-workflows.tsx',
  },
  {
    name: 'apps',
    kind: 'hook',
    export: 'useAppsList',
    module: 'features/data-apps-index/useAppsList',
    user: 'apps/index.tsx',
    admin: 'admin/apps.tsx',
  },
  {
    name: 'issues',
    kind: 'hook',
    export: 'useIssuesList',
    module: 'features/issues/useIssuesList',
    user: 'me/issues.tsx',
    admin: 'admin/issues.tsx',
  },
]
