import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { INTENT_WORDS, reportErrorText, reportsApi, type ReportTarget } from './report'

const VERB = 'Someone reported a problem with this. Fix it, then mark the report resolved.'

export function OpenReports({ api, target }: { api: ApiClient; target: ReportTarget }) {
  const client = useMemo(() => reportsApi(api), [api])
  const queryClient = useQueryClient()
  const key = ['knowledge', 'open-reports', target.type, target.id]
  const open = useQuery({ queryKey: key, queryFn: () => client.open(target), retry: false })
  const resolve = useMutation({
    mutationFn: (reportId: string) => client.resolve(reportId),
    onSuccess: () => {
      if (!window.location.pathname.startsWith('/inbox'))
        toast.success('Marked resolved. The person who reported it is told.')
      void queryClient.invalidateQueries({ queryKey: ['knowledge', 'open-reports'] })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
    },
    onError: (error) => toast.error(reportErrorText(error)),
  })
  const reports = open.data ?? []
  if (reports.length === 0) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {reports.map((report) => (
        <Note
          key={report.report_id}
          tone="warn"
          heading="Waiting on you"
          actions={[
            {
              label: 'Mark resolved',
              onClick: () => {
                if (!resolve.isPending) resolve.mutate(report.report_id)
              },
            },
          ]}
        >
          <p className="tw:m-0">{VERB}</p>
          <p className="tw:m-0 tw:mt-1">
            <strong>{report.reporter_name}</strong> · {INTENT_WORDS[report.intent]}
          </p>
          <p className="tw:m-0 tw:mt-1">“{report.note}”</p>
        </Note>
      ))}
    </div>
  )
}
