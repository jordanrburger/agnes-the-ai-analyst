import { Button } from '@keboola/design'
import { StatusMark, type Column } from '../../patterns'
import type { StatusTone } from '../../patterns/statusWords'
import type { CoverageCell, CoverageSource, PageContext } from './types'

const CELL_STATUS: Record<string, { tone: StatusTone; label: string }> = {
  ok: { tone: 'ready', label: 'OK' },
  partial: { tone: 'needs-you', label: 'Partial' },
  missing: { tone: 'failed', label: 'Missing' },
}

export function coverageColumns(
  context: PageContext | undefined,
  onOpen: (source: CoverageSource, domain: string, cell: CoverageCell) => void,
): Column<CoverageSource>[] {
  const domains = context?.domains ?? []
  return [
    {
      id: 'source',
      header: 'Source',
      cell: (row) => (
        <>
          <strong>{row.name || row.source_id}</strong> <small>{row.source_type}</small>
        </>
      ),
    },
    ...domains.map((domain): Column<CoverageSource> => ({
      id: domain.key,
      header: domain.label,
      cell: (row) => {
        const cell = row.domains[domain.key]
        if (!cell) return null
        return (
          <Button
            variant="inline"
            aria-label={`${domain.label} for ${row.name || row.source_id}: ${cell.status}`}
            onClick={() => onOpen(row, domain.label, cell)}
          >
            <StatusMark {...(CELL_STATUS[cell.status] ?? { tone: 'unavailable', label: 'n/a' })} />
          </Button>
        )
      },
    })),
  ]
}

export function coverageSearchText(row: CoverageSource): string[] {
  return [row.name, row.source_id, row.source_type]
}

