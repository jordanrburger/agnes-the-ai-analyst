import { Badge, Link } from '@keboola/design'
import type { ComponentProps } from 'react'
import {
  FactList,
  IndexBody,
  StateView,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { datasetObjectHref, modelRootHref } from './links'
import type { SemanticFieldRow, SemanticObjectDetail } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const EXPRESSION = 'tw:whitespace-pre-wrap tw:break-words'

const AI_GROUPS: Array<[keyof NonNullable<SemanticObjectDetail['ai']>, string]> = [
  ['keywords', 'Keywords'],
  ['synonyms', 'Synonyms'],
  ['anti_keywords', 'Anti-keywords'],
  ['hints', 'Hints'],
  ['warnings', 'Warnings'],
]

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
  if (values.length === 0) {
    return <span className="tw:text-xs tw:italic tw:text-muted-foreground">None declared.</span>
  }
  if (CHIP_GROUPS.has(group)) {
    return (
      <span className="tw:flex tw:flex-wrap tw:gap-1">
        {values.map((value) => (
          <Pill key={value} color={group === 'anti_keywords' ? 'orange-inverse' : 'gray-inverse'}>
            {value}
          </Pill>
        ))}
      </span>
    )
  }
  return (
    <ul className="tw:m-0 tw:pl-4 tw:text-sm tw:text-muted-foreground">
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
        <div className="tw:flex tw:flex-col tw:gap-4">
          {ai.instructions && <p className="tw:m-0">{ai.instructions}</p>}
          {ai.examples.length > 0 && (
            <p className="tw:m-0">
              <strong>Examples:</strong> {ai.examples.join(' · ')}
            </p>
          )}
          <dl
            className="tw:m-0 tw:grid tw:gap-4"
            style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }}
          >
            {AI_GROUPS.map(([group, label]) => (
              <div key={group} data-ai-group={group} className="tw:flex tw:flex-col tw:gap-2">
                <dt className="tw:text-xs tw:font-semibold">{label}</dt>
                <dd className="tw:m-0">{aiGroupValues(group, ai[group] as string[])}</dd>
              </div>
            ))}
          </dl>
        </div>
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
            messages={{ loading: 'Loading…', empty: 'No fields declared.' }}
          />
        ) : (
          <StateView state="empty" message="No fields declared." />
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
      body: (
        <>
          {metric.expressions.length > 0 ? (
            metric.expressions.map((e, i) => (
              <div key={i}>
                <Pill>{e.dialect}</Pill>
                <pre className={EXPRESSION}>{e.expression}</pre>
              </div>
            ))
          ) : (
            <StateView state="empty" message="No expression declared." />
          )}
          {detail.registry_href && (
            <p>
              <Link href={detail.registry_href}>Open in the metric registry →</Link>
            </p>
          )}
        </>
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
    <Link href={datasetObjectHref(detail.slug, name, modelId)}>{name}</Link>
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
          <pre className={EXPRESSION}>{constraint.rule}</pre>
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

function modelFacts(detail: SemanticObjectDetail, modelId?: string): Fact[] {
  const detached = detail.sync_mode === 'detached'
  const facts: Fact[] = []
  if (detail.is_imported) facts.push({ label: 'Source', value: detail.source_label })
  if (detail.source_ref) facts.push({ label: 'Source ref', value: detail.source_ref })
  facts.push(
    {
      label: 'Model',
      value: <Link href={modelRootHref(detail.slug, modelId)}>{detail.model_name}</Link>,
    },
    {
      label: 'Sync',
      value: (
        <Pill
          color={detached ? 'amber-inverse' : 'green-inverse'}
          data-sync={detached ? 'detached' : 'synced'}
        >
          {detached ? 'Detached' : 'Synced'}
        </Pill>
      ),
    },
  )
  return facts
}

export function asideSections(isAdmin: boolean, modelId?: string) {
  return (detail: SemanticObjectDetail): DetailSection[] => {
    const sections: DetailSection[] = [
      {
        id: 'slb-model-facts',
        title: 'Model',
        body: <FactList facts={modelFacts(detail, modelId)} />,
      },
    ]
    if (isAdmin) {
      sections.push({
        id: 'slb-manage',
        title: 'Manage this model',
        meta: 'Admin',
        body: (
          <Link href="/admin/semantic-layer">
            Semantic layer health <span aria-hidden="true">→</span>
          </Link>
        ),
      })
    }
    return sections
  }
}
