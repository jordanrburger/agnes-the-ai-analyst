import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { humanError } from '../../api/errorMessages'
import { ListRow, StateView } from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { formatNumber } from '../../patterns/numberFormat'
import { peopleKey, searchAll } from './api'
import { agentLedUnits, type UnitNode } from './model'
import { OrgTree, type OrgTreeOpen } from './OrgTree'

export type ReportingLinesShow = 'people' | 'agents'

export function useReportingLines(show: ReportingLinesShow) {
  const search = { includeAgents: show === 'agents' }
  return useQuery({
    queryKey: [...peopleKey(search), 'all'],
    queryFn: () => searchAll(search),
  })
}

export function ReportingLinesPane({
  show,
  onShow,
  units,
  opener,
  phone,
}: {
  show: ReportingLinesShow
  onShow: (show: ReportingLinesShow) => void
  units: readonly UnitNode[]
  opener: OrgTreeOpen
  phone: boolean
}) {
  const rows = useReportingLines(show)
  const agentLed = useMemo(() => (show === 'agents' ? agentLedUnits(units) : []), [units, show])
  const data = rows.data
  return (
    <div className="split-view__list">
      <ListPaneHeader
        title="Who reports to whom"
        phone={phone}
        tabs={{
          label: 'Show',
          items: [
            { value: 'people', label: 'People' },
            { value: 'agents', label: 'People and agents' },
          ],
          value: show,
          onChange: (value) => onShow(value === 'agents' ? 'agents' : 'people'),
        }}
      />
      <div className="split-view__rows">
        {rows.isPending ? (
          <StateView state="loading" message="Loading reporting lines" />
        ) : rows.isError ? (
          <StateView
            state="failed"
            message={`The reporting lines could not be loaded. ${humanError(rows.error)}`}
            action={<Button onClick={() => void rows.refetch()}>Try again</Button>}
          />
        ) : !data || data.items.length === 0 ? (
          <StateView
            state="empty"
            title="Nobody is in the directory yet"
            message="An admin imports an HR export."
          />
        ) : (
          <>
            <OrgTree rows={data.items} agentLed={agentLed} opener={opener} underAccountable />
            {data.more > 0 && (
              <ListRow
                interactive={false}
                muted
                title={`Showing ${formatNumber(data.items.length)} of ${formatNumber(data.total)}. Search People for the rest.`}
              />
            )}
          </>
        )}
      </div>
    </div>
  )
}
