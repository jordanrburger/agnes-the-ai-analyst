import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { IndexPage } from '../../patterns'
import { designSystemsApi } from '../../features/artifacts-design-systems/api'
import {
  DesignSystemCard,
  designSystemColumns,
  searchText,
} from '../../features/artifacts-design-systems/columns'
import {
  NewDesignSystemPanel,
  type NewDesignSystemValues,
} from '../../features/artifacts-design-systems/NewDesignSystemPanel'
import {
  DesignSystemsTabs,
  StarterSystemsCallout,
} from '../../features/artifacts-design-systems/Toolbar'
import { ApiError } from '../../api/errors'

const LIST_QUERY_KEY = ['design-systems'] as const
const EXAMPLES_QUERY_KEY = ['design-systems', 'examples'] as const
const CONTENT_SYSTEMS_COUNT_KEY = ['content-systems', 'count'] as const

export const Route = createFileRoute('/artifacts/design-systems')({
  component: DesignSystemsRoute,
})

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function DesignSystemsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => designSystemsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [panelOpen, setPanelOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [createError, setCreateError] = useState<string | null>(null)
  const panelSession = useRef(0)
  const isAdmin = bootstrap.user.is_admin

  const list = useQuery({ queryKey: LIST_QUERY_KEY, queryFn: client.list })
  const contentSystems = useQuery({
    queryKey: CONTENT_SYSTEMS_COUNT_KEY,
    queryFn: client.countContentSystems,
  })
  const examples = useQuery({
    queryKey: EXAMPLES_QUERY_KEY,
    queryFn: client.listExamples,
    enabled: isAdmin,
  })

  const rows = list.data?.data ?? []
  const hostConfigured = list.data?.reader_host_configured ?? false
  const have = new Set(rows.map((r) => r.slug))
  const missingExamples = (examples.data ?? []).filter((e) => !have.has(e.slug))
  const examplesUnavailable = examples.error instanceof ApiError && examples.error.status === 503
  const examplesUnknown = examples.isError && !examplesUnavailable
  const showStarterCallout = isAdmin && (examplesUnknown || missingExamples.length > 0)

  const invalidateList = () => queryClient.invalidateQueries({ queryKey: LIST_QUERY_KEY })

  const openPanel = () => {
    panelSession.current += 1
    setPanelOpen(true)
  }

  const create = useMutation({
    mutationFn: ({ values }: { values: NewDesignSystemValues; session: number }) =>
      client.create(values),
    onSuccess: (_data, { session }) => {
      if (session === panelSession.current) {
        setPanelOpen(false)
        setCreateError(null)
      }
      toast('Design system created', 'success')
      return invalidateList()
    },
    onError: (e: ApiError, { session }) => {
      if (session === panelSession.current) setCreateError(errorMessage(e))
    },
  })

  const importExamples = useMutation({
    mutationFn: client.importExamples,
    onSuccess: (result) => {
      toast(`Imported ${result.imported.length} starter design system(s)`, 'success')
      return invalidateList()
    },
    onError: (e: Error) => toast('Import failed: ' + e.message, 'error'),
  })

  return (
    <IndexPage
      header={{
        eyebrow: 'Artifacts',
        title: 'Design systems',
        subtitle: 'Versioned token and component bundles an Artifact can render against.',
      }}
      tabs={
        <DesignSystemsTabs count={rows.length} contentSystemsCount={contentSystems.data ?? null} />
      }
      notice={
        showStarterCallout ? (
          <StarterSystemsCallout
            count={examplesUnknown ? null : missingExamples.length}
            busy={importExamples.isPending}
            onImport={() => importExamples.mutate()}
          />
        ) : undefined
      }
      search={{
        label: 'Filter design systems',
        placeholder: 'Filter design systems…',
        value: filter,
        onChange: setFilter,
        searchText,
      }}
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      primaryAction={{ label: 'New design system', onClick: openPanel }}
      cards={{
        card: (row) => <DesignSystemCard row={row} hostConfigured={hostConfigured} />,
        storageKey: 'artifacts-design-systems',
        defaultView: 'cards',
      }}
      body={{
        columns: designSystemColumns(hostConfigured),
        rowKey: (row) => row.id,
        messages: {
          loading: 'Loading design systems…',
          nothingFound: 'No design system matches this filter.',
          empty: (
            <>
              <div className="big">No design systems yet.</div>
              <div>
                {isAdmin ? 'Import the starter systems above, or create' : 'Create'} one here, then
                push a token/component bundle version onto it with{' '}
                <code>agnes design-system version</code>.
              </div>
            </>
          ),
          failed: list.error ? 'Failed to load: ' + errorMessage(list.error) : undefined,
        },
      }}
    >
      <NewDesignSystemPanel
        open={panelOpen}
        onOpenChange={(next) => {
          if (next) panelSession.current += 1
          setPanelOpen(next)
          if (!next) setCreateError(null)
        }}
        busy={create.isPending}
        error={createError}
        instanceName={bootstrap.instance.name}
        onCopied={(ok) =>
          toast(ok ? 'Prompt copied' : 'Could not copy the prompt', ok ? 'success' : 'error')
        }
        onSubmit={(values) => create.mutate({ values, session: panelSession.current })}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
