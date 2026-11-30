import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ConfirmAction, IndexPage, IndexSection, Note, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { improvementApi } from '../../../features/improvement/api'
import {
  CLOSED_FINDING_COLUMNS,
  FINDING_COLUMNS,
  FINDING_KIND_LABELS,
  findingSearchText,
  isLive,
  subjectName,
  withSkillColumn,
} from '../../../features/improvement/finding-columns'
import { FINDINGS_PATH, reviewRoles } from '../../../features/improvement/paths'
import type { TopicFinding } from '../../../features/improvement/types'
import { humanError } from '../../../api/errorMessages'
import { ImprovementTabs } from '../../../features/improvement/ImprovementTabs'
import { useUrlSearchTerm } from '../../../patterns/listState'

const SUBTITLE =
  'Conversation Topics and Categories that need attention: work there keeps failing, people keep running into knowledge nobody wrote down, or they keep teaching the assistant the same things. A daily check finds them and closes them once the condition has stayed clear for its whole window. A finding changes nothing by itself.'

export const Route = createFileRoute('/admin/improvement/findings')({
  component: FindingsRoute,
})

function FindingsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const [dismissing, setDismissing] = useState<TopicFinding | null>(null)
  const { term: openFilter, setTerm: setOpenFilter } = useUrlSearchTerm()
  const { term: closedFilter, setTerm: setClosedFilter } = useUrlSearchTerm('closed_q')
  const skillProposals = reviewRoles(bootstrap).skillProposals === true

  const queryKey = ['improvement', 'findings']
  const findings = useQuery({
    queryKey: [...queryKey, 'live'],
    queryFn: () => client.findings(['open', 'acted']),
  })
  const closedFindings = useQuery({
    queryKey: [...queryKey, 'closed'],
    queryFn: () => client.findings(['dismissed', 'resolved']),
  })
  const dismiss = useMutation({
    mutationFn: (id: string) => client.dismissFinding(id),
    onSuccess: () => {
      setDismissing(null)
      toast(
        'Dismissed. It comes back only if the condition clears for a full window and returns.',
        'success',
      )
      return queryClient.invalidateQueries({ queryKey })
    },
    onError: (e: Error) => toast('Could not dismiss it: ' + humanError(e), 'error'),
  })

  const data = findings.data
  const availability = data?.availability
  const open = data?.findings.filter(isLive)
  const closed = closedFindings.data?.findings.filter((row) => !isLive(row))

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<ImprovementTabs api={api} bootstrap={bootstrap} path={FINDINGS_PATH} />}
      intro={
        availability && !availability.available ? (
          <Note tone="warn" heading="Topic Findings are not running">
            {availability.reason}
          </Note>
        ) : undefined
      }
      sections={
        <>
          <IndexSection
            title="Needs attention"
            query={{ ...findings, data: open }}
            count={{ noun: 'finding' }}
            search={{
              label: 'Filter findings that need attention',
              value: openFilter,
              onChange: setOpenFilter,
              searchText: findingSearchText,
            }}
            nothingFound="No finding that needs attention matches the filter."
            empty={
              <StateView
                state="empty"
                message="No Topic or Category needs attention right now. The daily check adds one here when it does."
              />
            }
            body={{
              columns: withSkillColumn(FINDING_COLUMNS, skillProposals),
              rowKey: (row) => row.id,
              rowActions: {
                menu: (row: TopicFinding) => [
                  { label: 'Dismiss', onSelect: () => setDismissing(row) },
                ],
                label: (row: TopicFinding) =>
                  `Actions for ${FINDING_KIND_LABELS[row.kind].toLowerCase()} on ${subjectName(row)}`,
              },
              messages: {
                loading: 'Loading Topic Findings',
                empty: '',
                failed: findings.error ? 'Failed to load: ' + findings.error.message : undefined,
              },
            }}
          />
          <IndexSection
            title="Closed"
            query={{ ...closedFindings, data: closed }}
            count={{ noun: 'finding' }}
            search={{
              label: 'Filter closed findings',
              value: closedFilter,
              onChange: setClosedFilter,
              searchText: findingSearchText,
            }}
            nothingFound="No closed finding matches the filter."
            empty={
              <StateView state="empty" message="No finding has been dismissed or resolved yet." />
            }
            body={{
              columns: withSkillColumn(CLOSED_FINDING_COLUMNS, skillProposals),
              rowKey: (row) => row.id,
              messages: {
                loading: 'Loading closed Topic Findings',
                empty: '',
                failed: closedFindings.error
                  ? 'Failed to load: ' + closedFindings.error.message
                  : undefined,
              },
            }}
          />
        </>
      }
    >
      <ConfirmAction
        open={dismissing !== null}
        title="Dismiss this finding?"
        body={
          dismissing
            ? `${FINDING_KIND_LABELS[dismissing.kind]} on ${subjectName(dismissing)} leaves the list that needs attention. It is flagged again only after the condition has stayed clear for a full window and then returns.`
            : undefined
        }
        confirmLabel="Dismiss"
        busyLabel="Dismissing…"
        busy={dismiss.isPending}
        tone="primary"
        onCancel={() => setDismissing(null)}
        onConfirm={() => dismissing && dismiss.mutate(dismissing.id)}
      />
    </IndexPage>
  )
}
