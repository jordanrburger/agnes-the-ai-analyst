import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, IndexSection, RowActions, SectionTabs, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { PromoteDialog } from '../../../features/improvement/PromoteDialog'
import { improvementApi } from '../../../features/improvement/api'
import {
  ANNOTATION_COLUMNS,
  CONVERSATION_GAP_COLUMNS,
  GAP_COLUMNS,
  openGaps,
} from '../../../features/improvement/gap-columns'
import {
  improvementTabs,
  REVIEW_GUIDE_MENU,
  proposalPath,
  SOURCE_GAPS_PATH,
} from '../../../features/improvement/paths'
import type { PromoteBody, ProposalSummary } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const SUBTITLE =
  'Where a documented data source is wrong or silent, as people found out in conversation, and the annotations already layered over the semantic layer. Source gaps never enter Review on their own.'

export const Route = createFileRoute('/admin/improvement/source-gaps')({
  component: SourceGapsRoute,
})

function SourceGapsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()

  const gaps = useQuery({
    queryKey: ['improvement', 'proposals', 'semantic'],
    queryFn: () => client.proposals({ target_kind: 'semantic_model' }),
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
  const annotations = useQuery({
    queryKey: ['improvement', 'annotations'],
    queryFn: client.annotations,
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
    onError: (error: Error) => toast(`Could not promote it: ${error.message}`, 'error'),
  })
  const [foundFilter, setFoundFilter] = useState('')
  const [gapFilter, setGapFilter] = useState('')
  const [annotationFilter, setAnnotationFilter] = useState('')
  const annotationsOff = annotations.data === null
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, SOURCE_GAPS_PATH)} />}
      sections={
        <>
          <IndexSection
            title="Found in conversations"
            query={{ ...found, data: openGaps(found.data) }}
            count={{ noun: 'gap' }}
            search={{
              label: 'Filter gaps found in conversations',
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
          <IndexSection
            title="Semantic-layer findings"
            query={{ ...gaps, data: openGaps(gaps.data) }}
            count={{ noun: 'gap' }}
            search={{
              label: 'Filter source gaps',
              value: gapFilter,
              onChange: setGapFilter,
              searchText: (row) => [
                row.semantic?.address || row.title,
                row.semantic?.model_id ?? '',
                row.statement,
              ],
            }}
            nothingFound="No source gap matches the filter."
            empty={<StateView state="empty" message="No semantic-layer finding is waiting." />}
            body={{
              columns: GAP_COLUMNS,
              rowKey: (row) => row.id,
              onRowActivate: open,
              messages: {
                loading: 'Loading source gaps',
                empty: '',
                failed: gaps.error ? 'Failed to load: ' + gaps.error.message : undefined,
              },
            }}
          />
          <IndexSection
            title="Annotations"
            query={{ ...annotations, data: annotations.data ?? (annotationsOff ? [] : undefined) }}
            count={{ noun: 'annotation' }}
            search={{
              label: 'Filter annotations',
              value: annotationFilter,
              onChange: setAnnotationFilter,
              searchText: (row) => [row.address, row.model_id, row.status_reason ?? ''],
            }}
            nothingFound="No annotation matches the filter."
            empty={
              <StateView
                state="empty"
                message={
                  annotationsOff
                    ? 'Semantic annotations are turned off on this instance.'
                    : 'No annotation has been written yet.'
                }
              />
            }
            body={{
              columns: ANNOTATION_COLUMNS,
              rowKey: (row) => row.id,
              messages: {
                loading: 'Loading annotations',
                empty: '',
                failed: annotations.error
                  ? 'Failed to load: ' + annotations.error.message
                  : undefined,
              },
            }}
          />
        </>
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
