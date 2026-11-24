import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { detailBackFor } from '../../bootstrap'
import { DetailPage, Note } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { useFormSections } from '../../patterns/FormPage'
import { StateView } from '../../patterns/StateView'
import { dataAppDetailApi } from '../../features/data-app-detail/api'
import { CoverDialog } from '../../features/data-app-detail/CoverDialog'
import { CoverMark } from '../../features/data-app-detail/CoverMark'
import { DescriptionLine } from '../../features/data-app-detail/DescriptionLine'
import { DescriptionDialog } from '../../features/data-app-detail/DescriptionDialog'
import { useDataAppHeaderActions } from '../../features/data-app-detail/headerActions'
import {
  DEPLOYMENTS_QUERY_KEY,
  DETAIL_QUERY_KEY,
  READINESS_QUERY_KEY,
} from '../../features/data-app-detail/keys'
import { appFacts, appStatus } from '../../features/data-app-detail/present'
import { asideSections, mainSections } from '../../features/data-app-detail/sections'
import type { DataAppDetail } from '../../features/data-app-detail/types'

const FALLBACK_BACK = { href: '/apps', label: 'All apps' }

function returnTo(): string | null {
  const target = new URLSearchParams(window.location.search).get('return')
  return target && /^\/artifacts(?:[?#]|$)/.test(target) ? target : null
}

export const Route = createFileRoute('/apps/detail/$slug')({
  validateSearch: (search: Record<string, unknown>): { file?: string; return?: string } => ({
    ...(typeof search.file === 'string' && search.file ? { file: search.file } : {}),
    ...(typeof search.return === 'string' ? { return: search.return } : {}),
  }),
  component: DataAppDetailRoute,
})

function DataAppDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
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
  const canDiscuss =
    bootstrap.switches?.data_app_discuss_chat === true &&
    bootstrap.user.can_chat !== false &&
    query.data?.can_author !== false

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
  const fromList = returnTo()
  const back = fromList
    ? { href: fromList, label: 'Artifacts' }
    : (detailBackFor(bootstrap, `/apps/detail/${slug}`) ?? FALLBACK_BACK)

  return (
    <DetailPage<DataAppDetail>
      query={query}
      header={(app) => ({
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
      })}
      notes={(app) =>
        app.trashed_at ? (
          <Note tone="warn" heading="This app is in trash">
            {app.kind === 'linked'
              ? 'Nobody can open or change it here. Its listing and who it was shared with are kept. Restore it to bring it back as it was, or delete it permanently.'
              : 'Nobody can open or change it, and it is not running. Its code, files, secrets and the data it collected are kept. Restore it to bring it back as it was, or delete it permanently.'}
          </Note>
        ) : app.state_detail ? (
          <Note tone="warn">{app.state_detail}</Note>
        ) : null
      }
      sections={(app) =>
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
              agentAccess: bootstrap.switches?.agent_data_app_access === true,
              openShare: actions?.openShare,
              codeOpen,
              onCodeOpenChange: setCodeOpen,
            })
      }
      aside={(app) =>
        app.trashed_at
          ? []
          : asideSections(app, {
              api,
              canManage,
              isAdmin: bootstrap.user.is_admin,
              isOwner: app.owner_user_id === bootstrap.user.id,
              instanceName: bootstrap.instance.name,
              openShare: actions?.openShare,
            })
      }
      stickyAside
      sectionsBar
      loading="Loading app…"
      failed={<StateView state="failed" message="Failed to load this app." />}
      notFound={<StateView state="not_found" message="This app no longer exists." />}
    >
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
    </DetailPage>
  )
}
