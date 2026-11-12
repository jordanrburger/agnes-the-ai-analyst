import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import {
  AppLink,
  CodeBlock,
  FactList,
  IndexBody,
  StateView,
  type Column,
  type DetailSection,
} from '../../patterns'
import { datasetObjectHref } from './links'
import type { SemanticFieldRow, SemanticObjectDetail } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const AI_GROUPS: Array<[keyof NonNullable<SemanticObjectDetail['ai']>, string]> = [
  ['keywords', 'Keywords'],
  ['synonyms', 'Synonyms'],
  ['anti_keywords', 'Anti-keywords'],
  ['hints', 'Hints'],
  ['warnings', 'Warnings'],
]

const FIELDS_EMPTY =
  'No fields are declared for this dataset yet. An admin adds them to the semantic model.'

const EXPRESSION_EMPTY =
  'No SQL expression is declared for this metric yet. An admin adds it to the semantic model.'

const CHIP_GROUPS = new Set(['keywords', 'synonyms', 'anti_keywords'])

function roleColor(role: string): BadgeColor {
  if (role === 'Primary key') return 'blue-inverse'
  if (role === 'Time dimension' || role === 'Dimension') return 'green-inverse'
  return 'gray-inverse'
}

function Pill({ color = 'gray-inverse', ...rest }: ComponentProps<typeof Badge>) {
  return <Badge variant="pill" color={color} {...rest} />
}

const FIELD_COLUMNS: Column<SemanticFieldRow>[] = [
  { id: 'name', header: 'Name', cell: (f) => f.name },
  { id: 'type', header: 'Type', cell: (f) => <Pill>{f.datatype}</Pill> },
  {
    id: 'role',
    header: 'Role',
    cell: (f) => (
      <Pill color={roleColor(f.role)} data-role-color={roleColor(f.role)}>
        {f.role}
      </Pill>
    ),
  },
  { id: 'description', header: 'Description', cell: (f) => f.description },
]

function aiGroupValues(group: string, values: string[]) {
  if (values.length === 0) return <span>None declared.</span>
  if (CHIP_GROUPS.has(group)) {
    return (
      <>
        {values.map((value) => (
          <Pill key={value} color={group === 'anti_keywords' ? 'orange-inverse' : 'gray-inverse'}>
            {value}
          </Pill>
        ))}
      </>
    )
  }
  return (
    <ul>
      {values.map((value) => (
        <li key={value}>{value}</li>
      ))}
    </ul>
  )
}

function aiContextSection(detail: SemanticObjectDetail): DetailSection[] {
  const ai = detail.ai
  if (!ai) return []
  return [
    {
      id: 'slb-ai',
      title: 'AI context',
      body: (
        <>
          {ai.instructions && <p>{ai.instructions}</p>}
          {ai.examples.length > 0 && (
            <p>
              <strong>Examples:</strong> {ai.examples.join(' · ')}
            </p>
          )}
          <FactList
            layout="grid"
            facts={AI_GROUPS.map(([group, label]) => ({
              label,
              id: `ai-${group}`,
              value: aiGroupValues(group, ai[group] as string[]),
            }))}
          />
        </>
      ),
    },
  ]
}

function datasetSections(detail: SemanticObjectDetail): DetailSection[] {
  const dataset = detail.dataset
  if (!dataset) return []
  const sections: DetailSection[] = [
    {
      id: 'slb-fields',
      title: 'Fields',
      body:
        dataset.fields.length > 0 ? (
          <IndexBody<SemanticFieldRow>
            columns={FIELD_COLUMNS}
            rows={dataset.fields}
            rowKey={(f) => f.name}
            state="ready"
            messages={{ loading: 'Loading…', empty: FIELDS_EMPTY }}
          />
        ) : (
          <StateView state="empty" message={FIELDS_EMPTY} />
        ),
    },
  ]
  if (dataset.source) {
    sections.push({
      id: 'slb-source-table',
      title: 'Source table',
      body: <p>{dataset.source}</p>,
    })
  }
  return sections
}

function metricSections(detail: SemanticObjectDetail): DetailSection[] {
  const metric = detail.metric
  if (!metric) return []
  return [
    {
      id: 'slb-expression',
      title: 'SQL expression',
      body:
        metric.expressions.length > 0 ? (
          <>
            {metric.expressions.map((e, i) => (
              <div key={i}>
                <Pill>{e.dialect}</Pill>
                <CodeBlock code={e.expression} label={`SQL expression (${e.dialect})`} />
              </div>
            ))}
          </>
        ) : (
          <StateView state="empty" message={EXPRESSION_EMPTY} />
        ),
    },
  ]
}

function datasetLink(
  detail: SemanticObjectDetail,
  name: string,
  linked: boolean,
  modelId?: string,
) {
  return linked ? (
    <AppLink href={datasetObjectHref(detail.slug, name, modelId)}>{name}</AppLink>
  ) : (
    <span>{name}</span>
  )
}

function relationshipSections(detail: SemanticObjectDetail, modelId?: string): DetailSection[] {
  const relationship = detail.relationship
  if (!relationship) return []
  return [
    {
      id: 'slb-linkage',
      title: 'Linkage',
      body: (
        <>
          <div>
            {datasetLink(detail, relationship.from_name, relationship.from_linked, modelId)}{' '}
            <span>→</span>{' '}
            {datasetLink(detail, relationship.to_name, relationship.to_linked, modelId)}
          </div>
          <p>
            {relationship.from_columns.join(', ')} = {relationship.to_columns.join(', ')}
          </p>
        </>
      ),
    },
  ]
}

function constraintSections(detail: SemanticObjectDetail): DetailSection[] {
  const constraint = detail.constraint
  if (!constraint) return []
  const tip =
    'Error makes validate-query report valid: false; warning is recorded for reference. Neither ever blocks a query — enforcement is soft.'
  const isError = constraint.severity.toLowerCase() === 'error'
  return [
    {
      id: 'slb-rule',
      title: 'Rule',
      body: (
        <>
          <p>
            <Pill
              color={isError ? 'orange-inverse' : 'amber-inverse'}
              data-severity={isError ? 'error' : 'warning'}
              title={tip}
              aria-label={tip}
            >
              {constraint.severity || 'warning'}
            </Pill>{' '}
            · {constraint.constraint_type || '—'}
          </p>
          <CodeBlock code={constraint.rule} label="Rule" />
          <p>Applies to metrics: {constraint.metrics.join(', ')}</p>
          <p>
            Only <code>required_filter</code> constraints are statically checkable today — an
            error-severity constraint of any other type is advisory only, exactly like a warning,
            until <code>validate-query</code> gains a checker for it.
          </p>
        </>
      ),
    },
  ]
}

function glossarySections(detail: SemanticObjectDetail): DetailSection[] {
  const glossary = detail.glossary
  if (!glossary) return []
  return [
    {
      id: 'slb-definition',
      title: 'Definition',
      body: (
        <>
          <p>{glossary.definition}</p>
          {glossary.see_also.length > 0 && <p>See also: {glossary.see_also.join(', ')}</p>}
        </>
      ),
    },
  ]
}

export function mainSections(modelId?: string) {
  return (detail: SemanticObjectDetail): DetailSection[] => [
    ...datasetSections(detail),
    ...metricSections(detail),
    ...relationshipSections(detail, modelId),
    ...constraintSections(detail),
    ...glossarySections(detail),
    ...aiContextSection(detail),
  ]
}

export function asideSections(detail: SemanticObjectDetail): DetailSection[] {
  if (!detail.source_ref) return []
  return [
    {
      id: 'slb-reference',
      title: 'Reference',
      body: <FactList facts={[{ label: 'Source ref', value: detail.source_ref }]} />,
    },
  ]
}
