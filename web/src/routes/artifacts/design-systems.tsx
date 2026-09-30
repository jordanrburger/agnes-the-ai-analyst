import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { IndexPage } from '../../patterns'
import { designSystemsApi } from '../../features/artifacts-design-systems/api'
import {
  DesignSystemCard,
  designSystemColumns,
} from '../../features/artifacts-design-systems/columns'
import {
  NewDesignSystemPanel,
  type NewDesignSystemValues,
} from '../../features/artifacts-design-systems/NewDesignSystemPanel'
import {
  DesignSystemsToolbar,
  StarterSystemsCallout,
} from '../../features/artifacts-design-systems/Toolbar'
import type { ApiError } from '../../api/errors'

const LIST_QUERY_KEY = ['design-systems'] as const
const EXAMPLES_QUERY_KEY = ['design-systems', 'examples'] as const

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
  const [createError, setCreateError] = useState<string | null>(null)
  const isAdmin = bootstrap.user.is_admin

  const list = useQuery({ queryKey: LIST_QUERY_KEY, queryFn: client.list })
  const examples = useQuery({
    queryKey: EXAMPLES_QUERY_KEY,
    queryFn: client.listExamples,
    enabled: isAdmin,
  })

  const rows = list.data?.data ?? []
  const hostConfigured = list.data?.reader_host_configured ?? false
  const have = new Set(rows.map((r) => r.slug))
  const missingExamples = (examples.data ?? []).filter((e) => !have.has(e.slug))

  const invalidateList = () => queryClient.invalidateQueries({ queryKey: LIST_QUERY_KEY })

  const create = useMutation({
    mutationFn: (values: NewDesignSystemValues) => client.create(values),
    onSuccess: () => {
      setPanelOpen(false)
      setCreateError(null)
      toast('Design system created', 'success')
      return invalidateList()
    },
    onError: (e: ApiError) => setCreateError(errorMessage(e)),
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
      tabs={<DesignSystemsToolbar count={rows.length} onNew={() => setPanelOpen(true)} />}
      notice={
        isAdmin && missingExamples.length > 0 ? (
          <StarterSystemsCallout
            count={missingExamples.length}
            busy={importExamples.isPending}
            onImport={() => importExamples.mutate()}
          />
        ) : undefined
      }
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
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
          setPanelOpen(next)
          if (!next) setCreateError(null)
        }}
        busy={create.isPending}
        error={createError}
        onSubmit={(values) => create.mutate(values)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
