import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import {
  EditableRows,
  FactList,
  Note,
  ResultTable,
  SidePanelSection,
  StateView,
  type EditableChoice,
  type EditableColumn,
  type EditableRowEntry,
  type RowValues,
} from '../../patterns'
import type { PolicyClient, PolicyColumn } from './policyApi'
import {
  MASKS,
  maskOptions,
  maskTakesGroups,
  OPERATORS,
  OPERATORS_WITH_VALUE,
  newTier,
  tierProblem,
  tierRevealOptions,
  type MaskValues,
  type RuleValues,
  type Tier,
} from './policyModel'
import { Segmented } from '../../patterns/Segmented'
import { pluralize } from '../../patterns/pluralize'
import { TierEditor } from './TierEditor'

export interface AppliedRules {
  rules: RuleValues[]
  combine: string
  masks: MaskValues[]
}

export const NO_RULES: AppliedRules = { rules: [], combine: 'and', masks: [] }

interface Keyed<T> {
  key: string
  values: T
}

const FALLBACKS = MASKS.filter(
  (m) => m.value !== 'tiered' && m.value !== 'unmask' && m.value !== 'hide',
)

let nextKey = 0
const freshKey = () => `new-${++nextKey}`

function columnLabel(column: PolicyColumn): string {
  return `${column.name} · ${column.type}${column.pii ? ' · PII' : ''}`
}

function ruleColumns(columns: PolicyColumn[]): EditableColumn[] {
  return [
    {
      id: 'column',
      kind: 'select',
      header: 'Column',
      placeholder: 'Choose a column',
      options: columns.map((c) => ({ value: c.name, label: columnLabel(c) })),
      validate: (value) => (value ? undefined : 'Choose a column'),
    },
    {
      id: 'op',
      kind: 'select',
      header: 'Rule',
      options: OPERATORS.map((o) => ({ value: o.value, label: o.label })),
    },
    {
      id: 'value',
      kind: 'text',
      header: 'Value',
      placeholder: 'value, or comma-separated values',
      enabledWhen: (values) => OPERATORS_WITH_VALUE.has(values.op ?? ''),
      validate: (value) => (value.trim() ? undefined : 'Enter a value'),
    },
  ]
}

function maskColumns(
  columns: PolicyColumn[],
  remote: boolean,
  groups: readonly EditableChoice[],
): EditableColumn[] {
  const byName = new Map(columns.map((c) => [c.name, c]))
  return [
    {
      id: 'column',
      kind: 'select',
      header: 'Column',
      placeholder: 'Choose a column',
      options: columns.map((c) => ({ value: c.name, label: columnLabel(c) })),
      validate: (value, _values, all) => {
        if (!value) return 'Choose a column'
        return all.filter((row) => row.column === value).length > 1
          ? `${value} is masked twice`
          : undefined
      },
    },
    {
      id: 'mask',
      kind: 'select',
      header: 'Mask',
      placeholder: 'Choose a mask',
      options: (values: RowValues) =>
        maskOptions(byName.get(values.column ?? ''), remote).map((m) => ({
          value: m.value,
          label: m.label,
        })),
      validate: (value) => (value ? undefined : 'Choose a mask'),
    },
    {
      id: 'groups',
      kind: 'multi',
      header: 'Reveal to groups',
      placeholder: 'Add a group',
      options: groups,
      allowCreate: true,
      enabledWhen: (values) => maskTakesGroups(values.mask ?? ''),
    },
    {
      id: 'fallback',
      kind: 'select',
      header: 'Everyone else',
      placeholder: 'Choose a default',
      enabledWhen: (values) => values.mask === 'tiered',
      options: FALLBACKS.map((m) => ({ value: m.value, label: m.label })),
      validate: (value) => (value ? undefined : 'Choose what everyone else sees'),
    },
  ]
}

function asRule(values: RowValues): RuleValues {
  return { column: values.column ?? '', op: values.op ?? 'eq', value: values.value ?? '' }
}

type MaskCells = Omit<MaskValues, 'tiers'>

function asMask(values: RowValues): MaskCells {
  return {
    column: values.column ?? '',
    mask: values.mask ?? '',
    groups: values.groups ?? '',
    fallback: values.fallback ?? '',
  }
}

function maskCells({ column, mask, groups, fallback }: MaskValues): MaskCells {
  return { column, mask, groups, fallback }
}

const sameTiers = (a: readonly Tier[], b: readonly Tier[]) =>
  JSON.stringify(a) === JSON.stringify(b)

const MAX_PROFILE_POLLS = 3

export function PolicyRules({
  tableId,
  remote,
  locked,
  client,
  applied,
  writtenAsSql,
  onOpenPolicy,
  onBuild,
  onDirtyChange,
}: {
  tableId: string
  remote: boolean
  locked: boolean
  client: PolicyClient
  applied: AppliedRules
  writtenAsSql: boolean
  onOpenPolicy: () => void
  onBuild: (next: AppliedRules) => Promise<void>
  onDirtyChange: (part: string, dirty: boolean) => void
}) {
  const [rules, setRules] = useState<{ values: RuleValues[]; invalid: number }>({
    values: applied.rules,
    invalid: 0,
  })
  const [masks, setMasks] = useState<{ values: Keyed<MaskCells>[]; invalid: number }>({
    values: applied.masks.map((values, n) => ({ key: `m${n}`, values: maskCells(values) })),
    invalid: 0,
  })
  const appliedTiers = useMemo<Record<string, Tier[]>>(
    () => Object.fromEntries(applied.masks.map((mask, n) => [`m${n}`, mask.tiers])),
    [applied.masks],
  )
  const [tiers, setTiers] = useState(appliedTiers)
  const [shownTiers, setShownTiers] = useState(appliedTiers)
  if (shownTiers !== appliedTiers) {
    setShownTiers(appliedTiers)
    setTiers(appliedTiers)
  }
  const tiersOf = (key: string) => tiers[key] ?? appliedTiers[key] ?? [newTier()]
  const tiered = masks.values.filter((row) => row.values.mask === 'tiered')
  const tiersChanged = tiered.some(
    (row) => !sameTiers(tiersOf(row.key), appliedTiers[row.key] ?? [newTier()]),
  )
  useEffect(() => {
    onDirtyChange('tiers', tiersChanged)
  }, [tiersChanged, onDirtyChange])
  const groups = useQuery({
    queryKey: ['admin-tables', 'policy', 'groups'],
    queryFn: () => client.groups(),
  })
  const groupNames = useMemo(() => (groups.data ?? []).map((group) => group.name), [groups.data])
  const groupChoices = useMemo(
    () => (groups.data ?? []).map((group) => ({ value: group.name, label: group.label })),
    [groups.data],
  )
  const groupLabels = useMemo(
    () => Object.fromEntries((groups.data ?? []).map((group) => [group.name, group.label])),
    [groups.data],
  )
  const [combine, setCombine] = useState(applied.combine)
  const [appliedCombine, setAppliedCombine] = useState(applied.combine)
  if (appliedCombine !== applied.combine) {
    setAppliedCombine(applied.combine)
    setCombine(applied.combine)
  }
  const combineChanged = combine !== applied.combine
  useEffect(() => {
    onDirtyChange('combine', combineChanged)
  }, [combineChanged, onDirtyChange])
  const [building, setBuilding] = useState(false)
  const [buildError, setBuildError] = useState<string | null>(null)
  const ruleRows = useMemo<Keyed<RuleValues>[]>(
    () => applied.rules.map((values, n) => ({ key: `r${n}`, values })),
    [applied.rules],
  )
  const maskRows = useMemo<Keyed<MaskCells>[]>(
    () => applied.masks.map((values, n) => ({ key: `m${n}`, values: maskCells(values) })),
    [applied.masks],
  )
  const queryClient = useQueryClient()
  const columnsKey = ['admin-tables', 'policy', tableId, 'columns']
  const columns = useQuery({
    queryKey: columnsKey,
    queryFn: () => client.columns(tableId),
    refetchInterval: (query) =>
      query.state.data?.profiling && query.state.dataUpdateCount < MAX_PROFILE_POLLS ? 3000 : false,
  })
  if (columns.isPending) return <StateView state="loading" message="Loading columns…" />
  if (columns.isError)
    return (
      <StateView
        state="failed"
        message="Could not load this table's columns. Close the panel and open it again, or write the policy on the Policy tab."
      />
    )
  if (!columns.data.schema_available)
    return (
      <StateView
        state="blocked"
        message="This table's schema could not be read, so its columns can't be listed. A remote table can be described once its source is attached, a materialized one once it has synced. Write the policy on the Policy tab instead."
      />
    )
  const list = columns.data.columns
  const byName = new Map(list.map((c) => [c.name, c]))
  const builtMasks: MaskValues[] = masks.values.map((row) => ({
    ...row.values,
    tiers: tiersOf(row.key),
  }))
  const tierInvalid = tiered.filter((row) =>
    tierProblem(tiersOf(row.key), tierRevealOptions(byName.get(row.values.column), remote)),
  ).length
  const fieldInvalid = rules.invalid + masks.invalid
  const invalid = fieldInvalid + tierInvalid
  const build = async () => {
    setBuilding(true)
    setBuildError(null)
    try {
      await onBuild({ rules: rules.values, combine, masks: builtMasks })
    } catch (error) {
      setBuildError(
        `${error instanceof Error ? error.message : 'Building the policy failed.'} Change the rules and build again, or write the SQL on the Policy tab.`,
      )
    } finally {
      setBuilding(false)
    }
  }
  return (
    <>
      {writtenAsSql ? (
        <Note
          tone="neutral"
          heading="The saved policy was written as SQL"
          actions={[{ label: 'Open the Policy tab', onClick: onOpenPolicy }]}
        >
          It can't be shown as rules here and is enforced as written. Building a policy from rules
          replaces it when you save.
        </Note>
      ) : null}
      <SidePanelSection
        title="Who sees which rows"
        description={
          writtenAsSql
            ? 'Each rule narrows the rows a caller sees.'
            : 'Each rule narrows the rows a caller sees. No rules means every row passes through.'
        }
        end={
          rules.values.length > 1 ? (
            <Segmented
              type="single"
              size="small"
              aria-label="How rules combine"
              value={combine}
              disabled={locked}
              onValueChange={(value) => value && setCombine(value)}
            >
              <Segmented.Item value="and">Match all</Segmented.Item>
              <Segmented.Item value="or">Match any</Segmented.Item>
            </Segmented>
          ) : null
        }
      >
        <EditableRows<Keyed<RuleValues>>
          label="Row rules"
          rows={ruleRows}
          rowKey={(row) => row.key}
          rowLabel={(row) => row.values.column || 'new rule'}
          columns={ruleColumns(list)}
          initial={(row) => ({ ...row.values })}
          empty={
            writtenAsSql ? 'No rules built yet.' : 'No row rules: every caller sees every row.'
          }
          add={{
            label: 'Add rule',
            create: () => ({
              key: freshKey(),
              values: { column: list[0]?.name ?? '', op: 'eq', value: '' },
            }),
          }}
          removable
          disabled={locked}
          onDirtyChange={(dirty) => onDirtyChange('rules', dirty)}
          onChange={(entries: EditableRowEntry<Keyed<RuleValues>>[], count) =>
            setRules({ values: entries.map((e) => asRule(e.values)), invalid: count })
          }
        />
      </SidePanelSection>
      <SidePanelSection
        title="Column masks"
        description="Mask a column for callers who shouldn't see it as-is. Unmasked columns pass through unchanged."
      >
        <EditableRows<Keyed<MaskCells>>
          label="Column masks"
          rows={maskRows}
          rowKey={(row) => row.key}
          rowLabel={(row) => row.values.column || 'new mask'}
          columns={maskColumns(list, remote, groupChoices)}
          initial={(row) => ({ ...row.values })}
          empty="No masks: every column passes through unchanged."
          add={{
            label: 'Add mask',
            create: () => ({
              key: freshKey(),
              values: { column: '', mask: '', groups: '', fallback: 'nullify' },
            }),
          }}
          removable
          disabled={locked}
          onDirtyChange={(dirty) => onDirtyChange('masks', dirty)}
          onChange={(entries: EditableRowEntry<Keyed<MaskCells>>[], count) =>
            setMasks({
              values: entries.map((e) => ({ key: e.row.key, values: asMask(e.values) })),
              invalid: count,
            })
          }
        />
      </SidePanelSection>
      {tiered.map((row) => (
        <TierEditor
          key={row.key}
          column={row.values.column || 'the new column'}
          info={byName.get(row.values.column)}
          remote={remote}
          tiers={tiersOf(row.key)}
          groups={groupNames}
          groupLabels={groupLabels}
          groupsLoading={groups.isPending}
          groupsFailed={groups.isError}
          lockedReason={locked ? 'Row policies are not available for this table.' : undefined}
          onChange={(next) => setTiers((prev) => ({ ...prev, [row.key]: next }))}
        />
      ))}
      {invalid > 0 ? (
        <Note tone="warn">
          {fieldInvalid === 0
            ? 'Fix the tiers before building.'
            : `Fix ${pluralize(invalid, 'field')} before building.`}
        </Note>
      ) : null}
      {buildError ? <Note tone="danger">{buildError}</Note> : null}
      <div>
        <Button
          type="button"
          disabledReason={
            locked
              ? 'Row policies are not available for this table.'
              : fieldInvalid > 0
                ? 'Fix the highlighted rules first.'
                : tierInvalid > 0
                  ? 'Fix the tiers first.'
                  : undefined
          }
          isLoading={building}
          onClick={() => void build()}
        >
          Build policy
        </Button>
      </div>
      <SidePanelSection
        title="This table's columns"
        description="Types, sample values and how many distinct values each column has, to help pick rules and masks."
      >
        {columns.data.profiling ? (
          <Note tone="neutral">
            {(queryClient.getQueryState(columnsKey)?.dataUpdateCount ?? 0) >= MAX_PROFILE_POLLS
              ? 'Still profiling sample values. Close the panel and open it again to see them.'
              : 'Profiling sample values…'}
          </Note>
        ) : null}
        <ResultTable
          label="Columns of this table"
          columns={['Column', 'Type', 'Sample values', 'Distinct', 'PII']}
          rows={list.map((c) => [
            c.name,
            c.type,
            c.samples.slice(0, 3).join(', '),
            c.distinct ?? null,
            c.pii ? 'Likely' : '',
          ])}
          empty="No columns found."
        />
      </SidePanelSection>
      <SidePanelSection title="What each mask does">
        <FactList facts={MASKS.map((m) => ({ label: m.label, value: m.help }))} />
      </SidePanelSection>
    </>
  )
}
