import { Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { policyApi, type PolicyGroupsPreview } from '../admin-tables/policyApi'
import { Note, ResultTable, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import type { OverviewShare, OverviewTable } from './types'

type Outcome = { table: OverviewTable; preview: PolicyGroupsPreview | null }

const SOURCE_DECIDES = 'Decided by the source'
const UNAVAILABLE = 'Preview unavailable'

function tableName(t: OverviewTable): string {
  return t.display_name || t.name
}

function cellFor(preview: PolicyGroupsPreview | null, share: OverviewShare): string {
  if (!preview || preview.mapping_warning) return UNAVAILABLE
  const row = preview.groups.find((g) => g.group === share.group_key)
  if (!row) return 'Not previewed'
  if (row.error) return UNAVAILABLE
  if (row.row_verdict === 'all_rows') return 'All rows'
  if (row.row_verdict === 'no_rows') return 'No rows'
  if (typeof row.rows_visible === 'number' && typeof preview.rows_total === 'number')
    return `${formatNumber(row.rows_visible)} of ${formatNumber(preview.rows_total)}`
  return 'Some rows'
}

export function GroupVisibility({
  api,
  tables,
  sharing,
}: {
  api: ApiClient
  tables: OverviewTable[]
  sharing: OverviewShare[]
}) {
  const policied = tables.filter(
    (t) => !t.missing && t.has_access_policy && t.enforcement !== 'passthrough',
  )
  const passthrough = tables.filter((t) => !t.missing && t.enforcement === 'passthrough')
  const check = useMutation({
    mutationFn: async (): Promise<Outcome[]> => {
      const client = policyApi(api)
      const settled = await Promise.allSettled(
        policied.map((t) =>
          client.previewGroups(
            t.id,
            null,
            sharing.flatMap((s) => (s.group_key ? [s.group_key] : [])),
          ),
        ),
      )
      return settled.map((result, i) => ({
        table: policied[i]!,
        preview: result.status === 'fulfilled' ? result.value : null,
      }))
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  if (sharing.length === 0 || policied.length + passthrough.length === 0) return null
  const unavailable = (check.data ?? []).filter((o) =>
    sharing.some((s) => cellFor(o.preview, s) === UNAVAILABLE),
  )
  return (
    <>
      <Button
        type="button"
        variant="secondary"
        size="small"
        onClick={() => check.mutate()}
        isLoading={check.isPending}
      >
        Check what each group sees
      </Button>
      {check.isPending ? (
        <StateView state="loading" message="Previewing each shared group…" />
      ) : null}
      {check.isError ? (
        <Note tone="danger">
          The preview could not run. Try again, or preview each table from its access policy.
        </Note>
      ) : null}
      {unavailable.length > 0 ? (
        <Note tone="warn">
          {`Some groups could not be previewed for ${unavailable.map((o) => tableName(o.table)).join(', ')}. Open the table's access policy to preview it there.`}
        </Note>
      ) : null}
      {check.data ? (
        <ResultTable
          label="Rows each shared group sees"
          caption="Counts rows as a member of only that group would see them, without their email or other identity. Columns a policy hides, and rules that depend on who the person is, show in the table's own policy preview."
          columns={['Table', ...sharing.map((s) => s.group_name)]}
          rows={[
            ...check.data.map((o) => [
              tableName(o.table),
              ...sharing.map((s) => cellFor(o.preview, s)),
            ]),
            ...passthrough.map((t) => [tableName(t), ...sharing.map(() => SOURCE_DECIDES)]),
          ]}
        />
      ) : null}
    </>
  )
}
