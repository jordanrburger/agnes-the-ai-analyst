import { Button } from '@keboola/design'
import { ArrowLeft } from '@keboola/design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, SidePanelSection } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { UrlTabs } from '../../patterns/UrlTabs'
import { DEPLOYMENTS_QUERY_KEY } from './keys'
import { refreshDeployedState } from './refreshDeployedState'
import { mainSections } from './sections'
import type { DataAppDetail } from './types'

export const APP_OPS_TABS = ['deployments', 'logs', 'jobs', 'usage'] as const

export type AppOpsTab = (typeof APP_OPS_TABS)[number]

const TAB_SECTIONS: Record<AppOpsTab, { label: string; ids: string[] }> = {
  deployments: { label: 'Deployments', ids: ['deployments'] },
  logs: { label: 'Logs', ids: ['logs'] },
  jobs: { label: 'Jobs', ids: ['jobs'] },
  usage: { label: 'Usage & cost', ids: ['usage', 'query-cost'] },
}

export function isAppOpsTab(value: unknown): value is AppOpsTab {
  return typeof value === 'string' && (APP_OPS_TABS as readonly string[]).includes(value)
}

export function opsTabsFor(app: DataAppDetail): AppOpsTab[] {
  if (app.kind !== 'hosted') return []
  return APP_OPS_TABS.filter((tab) => {
    if (tab === 'jobs') return !app.is_draft && app.repo_mode === 'internal'
    if (tab === 'usage') return !app.is_draft
    return true
  })
}

export interface AppOperationsProps {
  api: ApiClient
  app: DataAppDetail
  tab: AppOpsTab
  isAdmin: boolean
  canChat: boolean
  backHref: string
}

export function AppOperations({ api, app, tab, isAdmin, canChat, backHref }: AppOperationsProps) {
  const form = useFormSections()
  const queryClient = useQueryClient()
  const wasDeploying = useRef(app.state === 'deploying')
  useEffect(() => {
    const deploying = app.state === 'deploying'
    if (wasDeploying.current && !deploying) {
      void queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(app.slug) })
      void refreshDeployedState(queryClient, app.slug)
    }
    wasDeploying.current = deploying
  }, [app.state, app.slug, queryClient])
  const sections = mainSections(app, {
    api,
    canManage: true,
    isAdmin,
    canBindServiceAccount: false,
    form,
    canChat,
    agentAccess: false,
  })
  const tabs = opsTabsFor(app)
  return (
    <div className="tw:min-h-0 tw:flex-1 tw:overflow-y-auto">
      <div className="tw:mx-auto tw:flex tw:w-full tw:max-w-[1280px] tw:flex-col tw:gap-4 tw:px-6 tw:py-6">
        <div>
          <Button asChild variant="invisible" size="small">
            <AppLink href={backHref}>
              <ArrowLeft aria-hidden size={14} />
              {`Back to ${app.name}`}
            </AppLink>
          </Button>
        </div>
        <UrlTabs
          label="Operations"
          source={{ param: 'ops' }}
          defaultTab={tab}
          tabs={tabs.map((id) => ({
            id,
            title: TAB_SECTIONS[id].label,
            content: (
              <div className="tw:flex tw:flex-col tw:gap-6 tw:pt-4">
                {TAB_SECTIONS[id].ids.flatMap((sectionId) =>
                  sections
                    .filter((s) => s.id === sectionId)
                    .map((s) => (
                      <SidePanelSection key={s.id} title={s.title} description={s.meta}>
                        {s.body}
                      </SidePanelSection>
                    )),
                )}
              </div>
            ),
          }))}
        />
      </div>
      {form.guard}
    </div>
  )
}
