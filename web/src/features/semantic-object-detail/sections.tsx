import { StateView, type DetailSection } from '../../patterns'
import { datasetObjectHref, modelHref } from './links'
import type { SemanticObjectDetail } from './types'

const AI_GROUPS: Array<[keyof NonNullable<SemanticObjectDetail['ai']>, string]> = [
  ['keywords', 'Keywords'],
  ['synonyms', 'Synonyms'],
  ['anti_keywords', 'Anti-keywords'],
  ['hints', 'Hints'],
  ['warnings', 'Warnings'],
]

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="slb-fact">
      <span className="slb-fact__k">{label}</span>
      <span className="slb-fact__v">{value}</span>
    </div>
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
          <div className="slb-ai-groups">
            {AI_GROUPS.map(([group, label]) => {
              const values = ai[group] as string[]
              return (
                <div key={group} className={`slb-ai-group slb-ai-group--${group}`}>
                  <h3>{label}</h3>
                  {values.length > 0 ? (
                    <ul>
                      {values.map((value) => (
                        <li key={value}>{value}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="slb-ai-empty">None declared.</p>
                  )}
                </div>
              )
            })}
          </div>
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
          <table className="data-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Type</th>
                <th>Role</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {dataset.fields.map((f) => (
                <tr key={f.name}>
                  <td>{f.name}</td>
                  <td>
                    <span className="badge">{f.datatype}</span>
                  </td>
                  <td>
                    <span
                      className={
                        'badge' +
                        (f.role === 'Primary key'
                          ? ' badge--info'
                          : f.role === 'Time dimension' || f.role === 'Dimension'
                            ? ' badge--success'
                            : '')
                      }
                    >
                      {f.role}
                    </span>
                  </td>
                  <td>{f.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
                <span className="badge slb-expr-dialect">{e.dialect}</span>
                <pre className="slb-expr">{e.expression}</pre>
              </div>
            ))
          ) : (
            <StateView state="empty" message="No expression declared." />
          )}
          {detail.registry_href && (
            <p className="slb-registry-link">
              <a href={detail.registry_href}>Open in the metric registry →</a>
            </p>
          )}
        </>
      ),
    },
  ]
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
          <div className="slb-rel-sides">
            {relationship.from_linked ? (
              <a href={datasetObjectHref(detail.slug, relationship.from_name, modelId)}>
                {relationship.from_name}
              </a>
            ) : (
              <span>{relationship.from_name}</span>
            )}
            <span className="slb-rel-arrow">→</span>
            {relationship.to_linked ? (
              <a href={datasetObjectHref(detail.slug, relationship.to_name, modelId)}>
                {relationship.to_name}
              </a>
            ) : (
              <span>{relationship.to_name}</span>
            )}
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
  return [
    {
      id: 'slb-rule',
      title: 'Rule',
      body: (
        <>
          <p>
            <span
              className={`badge${constraint.severity.toLowerCase() === 'error' ? ' badge--danger' : ' badge--warn'}`}
              title={tip}
              aria-label={tip}
            >
              {constraint.severity || 'warning'}
            </span>{' '}
            · {constraint.constraint_type || '—'}
          </p>
          <pre className="slb-expr">{constraint.rule}</pre>
          <p>Applies to metrics: {constraint.metrics.join(', ')}</p>
          <p className="slb-severity-note">
            Only <code className="slb-rule-code">required_filter</code> constraints are statically
            checkable today — an error-severity constraint of any other type is advisory only,
            exactly like a warning, until <code className="slb-rule-code">validate-query</code>{' '}
            gains a checker for it.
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

export function asideSections(isAdmin: boolean, modelId?: string) {
  return (detail: SemanticObjectDetail): DetailSection[] => {
    const sections: DetailSection[] = [
      {
        id: 'slb-model-facts',
        title: 'Model',
        body: (
          <div className="slb-facts">
            {detail.is_imported && <Fact label="Source" value={detail.source_label} />}
            {detail.source_ref && <Fact label="Source ref" value={detail.source_ref} />}
            <div className="slb-fact">
              <span className="slb-fact__k">Model</span>
              <span className="slb-fact__v">
                <a href={modelHref(detail.slug, detail.back_tab, modelId)}>{detail.model_name}</a>
              </span>
            </div>
            <div className="slb-fact">
              <span className="slb-fact__k">Sync</span>
              <span className="slb-fact__v">
                <span
                  className={`badge${detail.sync_mode === 'detached' ? ' badge--warn' : ' badge--success'}`}
                >
                  {detail.sync_mode === 'detached' ? 'Detached' : 'Synced'}
                </span>
              </span>
            </div>
          </div>
        ),
      },
    ]
    if (isAdmin) {
      sections.push({
        id: 'slb-manage',
        title: 'Manage this model',
        body: (
          <a className="btn btn-secondary btn-sm" href="/admin/semantic-layer">
            Semantic layer health →
          </a>
        ),
      })
    }
    return sections
  }
}
