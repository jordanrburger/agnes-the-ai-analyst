import { useEffect, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation } from '@tanstack/react-router'
import type { ApiClient } from '../../api/client'
import { detailBackFor, type Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import { LoadFailed, Note, byUrgency, type DetailPageProps } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { useFormSections } from '../../patterns/FormPage'
import { StateView } from '../../patterns/StateView'
import { dataAppDetailApi } from './api'
import { CoverDialog } from './CoverDialog'
import { CoverMark } from './CoverMark'
import { DescriptionLine } from './DescriptionLine'
import { DescriptionDialog } from './DescriptionDialog'
import { useDataAppHeaderActions } from './headerActions'
import { DEPLOYMENTS_QUERY_KEY, DETAIL_QUERY_KEY, READINESS_QUERY_KEY } from './keys'
import { ADMIN_APPS_PAGE } from './paths'
import { appFacts, appStatus } from './present'
import { failedJobItems } from './jobNotes'
import { refreshDeployedState } from './refreshDeployedState'
import { asideSections, mainSections } from './sections'
import { sectionVisibility } from './sectionVisibility'
import { useSectionSummaries } from './useSectionSummaries'
import type { DataAppDetail } from './types'

const FALLBACK_BACK = { href: '/apps', label: 'All apps' }
const ADMIN_BACK = { href: ADMIN_APPS_PAGE, label: 'Apps' }

export interface DataAppDetailSearch {
  file?: string
  view?: string
  return?: string
}

export function validateDataAppDetailSearch(search: Record<string, unknown>): DataAppDetailSearch {
  return {
    ...(typeof search.file === 'string' && search.file ? { file: search.file } : {}),
    ...(typeof search.view === 'string' && search.view ? { view: search.view.slice(0, 128) } : {}),
    ...(typeof search.return === 'string' && /^\/artifacts(?:[?#]|$)/.test(search.return)
      ? { return: search.return }
      : {}),
  }
}

export function useDataAppDetailPage(
  slug: string,
  api: ApiClient,
  bootstrap: Bootstrap,
  search: DataAppDetailSearch,
  admin: boolean,
): { props: DetailPageProps<DataAppDetail>; body: ReactNode } {
  const client = dataAppDetailApi(api)

  const query = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => client.get(slug),
  })

  const queryClient = useQueryClient()
  const deploying = query.data?.state === 'deploying'
  const readiness = useQuery({
    queryKey: READINESS_QUERY_KEY(slug),
    queryFn: () => client.readiness(slug),
    enabled: deploying,
    refetchInterval: 4000,
  })

  useEffect(() => {
    if (deploying && readiness.data && readiness.data.state !== 'deploying') {
      void queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(slug) })
      void queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(slug) })
      void refreshDeployedState(queryClient, slug)
    }
  }, [deploying, readiness.data, queryClient, slug])

  const lookNext = useLookNext()
  useEffect(() => {
    if (query.data) {
      document.title = lookNext
        ? `${query.data.name} — ${bootstrap.instance.name}`
        : `${query.data.name} — Apps — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name, lookNext])

  const canManage =
    query.data !== undefined &&
    (query.data.can_edit ??
      (query.data.owner_user_id === bootstrap.user.id || bootstrap.user.is_admin))
  const agentAccess = bootstrap.switches?.agent_data_app_access === true
  const { searchStr } = useLocation()
  const summaries = useSectionSummaries(
    api,
    query.data,
    brandNames(bootstrap.instance).short,
    query.data && !query.data.trashed_at
      ? sectionVisibility(query.data, {
          canManage,
          agentAccess,
          isAdmin: bootstrap.user.is_admin,
        })
      : undefined,
  )
  const canDiscuss = bootstrap.user.can_chat !== false && query.data?.can_author !== false

  const form = useFormSections()
  const [editingDescription, setEditingDescription] = useState(false)
  const [editingCover, setEditingCover] = useState(false)
  const [codeOpen, setCodeOpen] = useState<boolean | null>(null)
  const trashEnabled = bootstrap.switches?.data_app_trash === true
  const actions = useDataAppHeaderActions(
    api,
    slug,
    query.data,
    canManage,
    canDiscuss,
    trashEnabled,
    bootstrap.artifacts?.viewer === true,
    bootstrap.switches?.data_app_viewer === true,
  )
  const fromList = admin ? undefined : search.return
  const back = admin
    ? ADMIN_BACK
    : fromList
      ? { href: fromList, label: 'Artifacts' }
      : (detailBackFor(bootstrap, `/apps/detail/${slug}`) ?? FALLBACK_BACK)

  const props: DetailPageProps<DataAppDetail> = {
    query,
    header: (app) => ({
      eyebrow: 'App',
      title: app.name,
      subtitle:
        canManage && app.kind === 'hosted' ? (
          <DescriptionLine app={app} canEdit onEdit={() => setEditingDescription(true)} />
        ) : (
          app.effective_description || undefined
        ),
      back,
      status: appStatus(app),
      facts: appFacts(app),
      kind: 'app',
      mark: (
        <CoverMark
          app={app}
          canEdit={canManage && app.kind === 'hosted' && !app.is_draft}
          onEdit={() => setEditingCover(true)}
        />
      ),
      primaryAction: actions?.primaryAction,
      secondaryAction: actions?.secondaryAction,
      menu: actions?.menu,
    }),
    notes: (app) => {
      if (app.trashed_at)
        return (
          <Note tone="warn" heading="This app is in trash">
            {app.kind === 'linked'
              ? 'Nobody can open or change it here. Its listing and who it was shared with are kept. Restore it to bring it back as it was, or delete it permanently.'
              : 'Nobody can open or change it, and it is not running. Its code, files, secrets and the data it collected are kept. Restore it to bring it back as it was, or delete it permanently.'}
          </Note>
        )
      const jobItems = failedJobItems(summaries.failedJobs, searchStr)
      if (jobItems.length === 0)
        return app.state_detail ? <Note tone="warn">{app.state_detail}</Note> : null
      return (
        <Note
          items={byUrgency([
            ...(app.state_detail
              ? [{ id: 'state', tone: 'warn' as const, title: app.state_detail }]
              : []),
            ...jobItems,
          ])}
        />
      )
    },
    sections: (app) =>
      app.trashed_at
        ? []
        : mainSections(app, {
            api,
            canManage,
            isAdmin: bootstrap.user.is_admin,
            canBindServiceAccount:
              bootstrap.user.is_admin && bootstrap.switches?.data_app_service_identity === true,
            form,
            canChat: bootstrap.user.can_chat === true,
            agentAccess,
            summaries,
            openShare: actions?.openShare,
            codeSearch: search,
            codeOpen,
            onCodeOpenChange: setCodeOpen,
          }),
    aside: (app) =>
      app.trashed_at
        ? []
        : asideSections(app, {
            api,
            canManage,
            isAdmin: bootstrap.user.is_admin,
            isOwner: app.owner_user_id === bootstrap.user.id,
            instanceName: bootstrap.instance.name,
            openShare: actions?.openShare,
          }),
    stickyAside: true,
    sectionsBar: true,
    loading: 'Loading app…',
    failed: <LoadFailed what="this app" query={query} />,
    notFound: <StateView state="not_found" message="This app no longer exists." />,
  }

  const body = (
    <>
      {form.guard}
      {query.data && canManage && query.data.kind === 'hosted' && (
        <CoverDialog
          api={api}
          app={query.data}
          open={editingCover}
          onClose={() => setEditingCover(false)}
        />
      )}
      {query.data && canManage && query.data.kind === 'hosted' && (
        <DescriptionDialog
          api={api}
          app={query.data}
          open={editingDescription}
          onClose={() => setEditingDescription(false)}
        />
      )}
      {actions?.dialog}
    </>
  )

  return { props, body }
}
