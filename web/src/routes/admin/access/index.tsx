import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { sectionTabsFor } from '../../../bootstrap'
import { ListPanePage, SectionTabs } from '../../../patterns'
import { useAccessByGroup } from '../../../features/admin-access/AccessByGroup'
import { ACCESS_HEADER } from '../../../features/admin-access/header'
import { BUILD_APPS } from '../../../features/admin-access/BuildApps'
import { clearWhenChanged } from '../../../patterns/listState'
import { useValidatedSearch } from '../../../useValidatedSearch'

type Dialog = 'new' | 'edit' | 'grant'
type AccessSearch = {
  open?: string
  view?: 'service-managed'
  q?: string
  members_q?: string
  dialog?: Dialog
  capability?: string
  elsewhere?: boolean
}

function validateSearch(raw: Record<string, unknown>): AccessSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const open = text(raw.open) ?? text(raw.group)
  const { dialog } = raw
  const resource = text(raw.resource) ?? ''
  const elsewhere =
    text(raw.lens) === 'simulate' ||
    ['person', 'resource', 'bundle'].includes(text(raw.by) ?? '') ||
    text(raw.user) !== undefined ||
    resource.startsWith('table:')
  return {
    elsewhere: elsewhere || undefined,
    open,
    view: raw.view === 'service-managed' ? raw.view : undefined,
    q: text(raw.q),
    members_q: text(raw.members_q),
    dialog:
      dialog === 'new' || (open && (dialog === 'edit' || dialog === 'grant')) ? dialog : undefined,
    capability: text(raw.capability) === BUILD_APPS ? BUILD_APPS : undefined,
  }
}

export const Route = createFileRoute('/admin/access/')({
  validateSearch,
  search: { middlewares: [clearWhenChanged('open', ['members_q'])] },
  component: AccessRoute,
})

function AccessRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  useEffect(() => {
    if (search.elsewhere) window.location.replace(window.location.href)
  }, [search.elsewhere])
  const view = useAccessByGroup({
    api,
    open: search.open,
    view: search.view,
    term: search.q ?? '',
    dialog: search.dialog,
    buildApps: search.capability === BUILD_APPS,
    ownedGroups: bootstrap.switches?.owned_groups === true,
    unitGroups:
      bootstrap.switches?.unit_groups === true && bootstrap.flags?.guards.people !== false,
    onSearch: (next, push) =>
      void navigate({
        search: (prev) => validateSearch({ ...prev, ...next }),
        replace: !push,
        resetScroll: false,
      }),
  })
  return (
    <ListPanePage
      header={ACCESS_HEADER}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/access')} />}
      list={view.list}
      pane={view.pane}
      empty={view.empty}
      paneKey={view.paneKey}
      recordOpen={view.recordOpen}
    >
      {view.dialogs}
    </ListPanePage>
  )
}
