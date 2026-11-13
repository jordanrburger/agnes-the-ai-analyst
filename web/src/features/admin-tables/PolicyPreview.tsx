import { Button, Label, MultiCombobox, TextInput } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  CodeBlock,
  Note,
  ResultTable,
  SidePanelSection,
  StateView,
  type ResultCell,
} from '../../patterns'
import type { PolicyClient } from './policyApi'
import { personaOf, previewTable } from './policyModel'
import { errorText } from './register'

import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

function count(n: number | null | undefined): string {
  return typeof n === 'number' ? formatNumber(n) : '—'
}

export function PolicyPreview({
  tableId,
  client,
  sql,
  source,
}: {
  tableId: string
  client: PolicyClient
  sql: string | null
  source: string
}) {
  const [email, setEmail] = useState('')
  const [groups, setGroups] = useState<string[]>([])
  const [missing, setMissing] = useState(false)
  const known = useQuery({
    queryKey: ['admin-tables', 'policy', 'groups'],
    queryFn: () => client.groups(),
  })
  const labels = useMemo(
    () => new Map((known.data ?? []).map((group) => [group.name, group.label])),
    [known.data],
  )
  const groupItems = useMemo(
    () => [
      ...(known.data ?? []).map((group) => group.name),
      ...groups.filter((g) => !labels.has(g)),
    ],
    [known.data, groups, labels],
  )
  const single = useMutation({
    mutationFn: (persona: NonNullable<ReturnType<typeof personaOf>>) =>
      client.preview(tableId, sql, persona),
    meta: { errorShownInline: true },
  })
  const all = useMutation({
    mutationFn: () => client.previewGroups(tableId, sql),
    meta: { errorShownInline: true },
  })
  const run = () => {
    const persona = personaOf(email, groups.join(', '))
    setMissing(!persona)
    if (persona) single.mutate(persona)
  }
  const table = single.data && !single.data.mapping_warning ? previewTable(single.data) : null
  const hidden = single.data?.columns.filter((c) => c.hidden).map((c) => c.name) ?? []
  const groupRows = all.data?.groups ?? []
  const seesAll = groupRows.filter(
    (g) => (all.data?.rows_total ?? 0) > 0 && g.rows_visible === all.data?.rows_total,
  )
  return (
    <>
      <Note tone="neutral">{source}</Note>
      <SidePanelSection
        title="Preview as one person"
        description="Runs the policy as a real user, or as an ad-hoc set of groups, without saving anything."
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          <div className="tw:flex tw:flex-col tw:gap-1">
            <Label htmlFor="policy-preview-email">User email</Label>
            <TextInput
              id="policy-preview-email"
              value={email}
              onValueChange={setEmail}
              placeholder="name@example.com"
            />
          </div>
          <div className="tw:flex tw:flex-col tw:gap-1">
            <Label htmlFor="policy-preview-groups">Or groups</Label>
            <MultiCombobox<string>
              id="policy-preview-groups"
              aria-label="Groups to preview as"
              placeholder="Add a group"
              items={groupItems}
              value={groups}
              isLoading={known.isPending}
              allowCreate
              canCreate={(query) => {
                const typed = query.trim().toLowerCase()
                return !(known.data ?? []).some(
                  (group) =>
                    group.name.toLowerCase() === typed || group.label.toLowerCase() === typed,
                )
              }}
              queryToCreateValue={(query) => query.trim()}
              itemToStringLabel={(group) => labels.get(group) ?? group}
              onValueChange={setGroups}
            />
          </div>
          <div>
            <Button type="button" onClick={run} isLoading={single.isPending}>
              Preview
            </Button>
          </div>
          {missing ? (
            <Note tone="warn">Enter a user email or a list of groups to preview as.</Note>
          ) : null}
          {single.isError ? (
            <Note tone="danger">
              {`The preview failed: ${errorText(single.error)} Fix the SQL on the Policy tab and try again.`}
            </Note>
          ) : null}
          {single.data?.mapping_warning ? (
            <Note tone="warn">{single.data.mapping_warning}</Note>
          ) : null}
          {table ? (
            <>
              <ResultTable
                label={
                  table.comparable
                    ? 'Sample rows before and after the policy'
                    : 'Rows this persona sees'
                }
                caption={[
                  `${count(single.data?.rows_visible)} of ${count(single.data?.rows_total)} rows visible`,
                  table.dropped > 0
                    ? `${pluralize(table.dropped, 'sample row', 'sample rows')} hidden from them, struck through below`
                    : null,
                  hidden.length > 0 ? `Hidden columns: ${hidden.join(', ')}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
                columns={table.columns}
                rows={table.rows as ResultCell[][]}
                changed={(row, column) => table.changed.has(`${row}:${column}`)}
                changedLabel="changed by the policy"
                removedRow={(row) => table.removedRows.has(row)}
                removedColumn={(column) => table.hiddenColumns.has(column)}
                removedLabel="hidden from this persona"
                empty={table.comparable ? 'The sample has no rows.' : 'This persona sees no rows.'}
              />
              {!table.comparable ? (
                <Note tone="neutral">
                  These are the rows this persona sees. A before and after comparison isn't
                  available for this policy, because its sample and the raw sample may cover
                  different rows.
                </Note>
              ) : null}
              {single.data?.transpiled ? (
                <CodeBlock
                  label={`Transpiled for ${single.data.transpiled.dialect}`}
                  code={single.data.transpiled.relation_sql}
                />
              ) : null}
            </>
          ) : null}
        </div>
      </SidePanelSection>
      <SidePanelSection
        title="Preview every group"
        description="Runs the policy once per group, to catch a group that unexpectedly sees everything."
        end={
          <Button
            type="button"
            variant="secondary"
            onClick={() => all.mutate()}
            isLoading={all.isPending}
          >
            Preview every group
          </Button>
        }
      >
        {all.isPending ? (
          <StateView state="loading" message="Running the preview for every group…" />
        ) : null}
        {all.isError ? (
          <Note tone="danger">
            {`The preview failed: ${errorText(all.error)} Fix the SQL on the Policy tab and try again.`}
          </Note>
        ) : null}
        {all.data?.mapping_warning ? <Note tone="warn">{all.data.mapping_warning}</Note> : null}
        {seesAll.length > 0 ? (
          <Note tone="warn">
            {`${seesAll.map((g) => g.label ?? g.group).join(', ')} ${pluralWord(seesAll.length, 'sees', 'see')} every row. Check the policy has an ELSE branch if that isn't intended.`}
          </Note>
        ) : null}
        {all.data && !all.data.mapping_warning ? (
          <ResultTable
            label="Rows each group sees"
            columns={['Group', 'Rows visible']}
            rows={groupRows.map((g) => [
              g.label ?? g.group,
              g.error ?? `${count(g.rows_visible)} of ${count(all.data?.rows_total)}`,
            ])}
            changed={(row) => seesAll.includes(groupRows[row]!)}
            changedLabel="sees every row"
            empty="There are no groups to preview."
          />
        ) : null}
      </SidePanelSection>
    </>
  )
}
