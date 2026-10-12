import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, IndexSection, SectionTabs, StateView } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  ANNOTATION_COLUMNS,
  GAP_COLUMNS,
  openGaps,
} from '../../../features/improvement/gap-columns'
import {
  improvementTabs,
  proposalPath,
  SOURCE_GAPS_PATH,
} from '../../../features/improvement/paths'
import type { ProposalSummary } from '../../../features/improvement/types'

const SUBTITLE =
  'Where a documented data source is wrong or silent, as people found out in conversation, and the annotations already layered over the semantic layer.'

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
  const annotations = useQuery({
    queryKey: ['improvement', 'annotations'],
    queryFn: client.annotations,
  })
  const [gapFilter, setGapFilter] = useState('')
  const [annotationFilter, setAnnotationFilter] = useState('')
  const annotationsOff = annotations.data === null
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, SOURCE_GAPS_PATH)} />}
      sections={
        <>
          <IndexSection
            title="Open gaps"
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
            nothingFound={<p>No source gap matches the filter.</p>}
            empty={<StateView state="empty" message="No source gap is waiting." />}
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
            nothingFound={<p>No annotation matches the filter.</p>}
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
    />
  )
}
