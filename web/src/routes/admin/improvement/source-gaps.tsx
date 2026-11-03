import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, IndexSection, RowActions, SectionTabs, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { PromoteDialog } from '../../../features/improvement/PromoteDialog'
import { improvementApi } from '../../../features/improvement/api'
import { CONVERSATION_GAP_COLUMNS, openGaps } from '../../../features/improvement/gap-columns'
import { SemanticEditsNote } from '../../../features/improvement/SemanticEditsNote'
import {
  semanticEditLinks,
  semanticEditsFallbackLinks,
} from '../../../features/improvement/semanticEdits'
import {
  improvementTabs,
  REVIEW_GUIDE_MENU,
  proposalPath,
  SOURCE_GAPS_PATH,
} from '../../../features/improvement/paths'
import type { PromoteBody, ProposalSummary } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'
import { humanError } from '../../../api/errorMessages'

const SUBTITLE =
  'What conversations showed to be wrong or missing in the data or in what is written down about it.'

export const Route = createFileRoute('/admin/improvement/source-gaps')({
  component: SourceGapsRoute,
})

function SourceGapsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()

  const semanticCounts = useQuery({
    queryKey: ['improvement', 'proposals', 'semantic', 'counts'],
    queryFn: async () =>
      (await client.proposalPage({ target_kind: 'semantic_model', limit: 1 })).status_counts ?? {},
  })
  const found = useQuery({
    queryKey: ['improvement', 'proposals', 'source_gap'],
    queryFn: async (): Promise<ProposalSummary[]> => {
      const [unverified, verified] = await Promise.all([
        client.proposals({ target_kind: 'source_gap', status: 'unverified' }),
        client.proposals({ target_kind: 'source_gap', status: 'verified' }),
      ])
      return [...unverified, ...verified].sort((a, b) =>
        (b.created_at ?? '').localeCompare(a.created_at ?? ''),
      )
    },
  })
  const queryClient = useQueryClient()
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const [promoting, setPromoting] = useState<ProposalSummary | null>(null)
  const promote = useMutation({
    mutationFn: ({ id, body }: { id: string; body: PromoteBody }) => client.promote(id, body),
    onSuccess: () => {
      setPromoting(null)
      toast('Promoted. It now waits in Review.', 'success')
      void queryClient.invalidateQueries({ queryKey: ['improvement'] })
    },
    onError: (error: Error) => toast(`Could not promote it: ${humanError(error)}`, 'error'),
  })
  const [foundFilter, setFoundFilter] = useState('')
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, SOURCE_GAPS_PATH)} />}
      notice={
        semanticCounts.data ? (
          <SemanticEditsNote links={semanticEditLinks(semanticCounts.data)} />
        ) : semanticCounts.isError ? (
          <SemanticEditsNote links={semanticEditsFallbackLinks} />
        ) : undefined
      }
      sections={
        <IndexSection
          title="Found in conversations"
          query={{ ...found, data: openGaps(found.data) }}
          count={{ noun: 'gap' }}
          search={{
            label: 'Search source gaps',
            placeholder: 'Search source gaps',
            value: foundFilter,
            onChange: setFoundFilter,
            searchText: (row) => [row.title, row.statement],
          }}
          nothingFound="No gap found in conversations matches the filter."
          empty={<StateView state="empty" message="No gap found in conversations is waiting." />}
          body={{
            columns: CONVERSATION_GAP_COLUMNS,
            rowKey: (row) => row.id,
            onRowActivate: open,
            rowActions: (row) =>
              row.gap_kind === 'fix' ? null : (
                <RowActions
                  actions={[
                    {
                      label: 'Promote',
                      disabled: promote.isPending,
                      onClick: () => setPromoting(row),
                    },
                  ]}
                />
              ),
            messages: {
              loading: 'Loading gaps found in conversations',
              empty: '',
              failed: found.error ? 'Failed to load: ' + found.error.message : undefined,
            },
          }}
        />
      }
    >
      {promoting && (
        <PromoteDialog
          open
          proposal={promoting}
          domains={domains.data ?? []}
          busy={promote.isPending}
          onCancel={() => setPromoting(null)}
          onPromote={(body) => promote.mutate({ id: promoting.id, body })}
        />
      )}
    </IndexPage>
  )
}
