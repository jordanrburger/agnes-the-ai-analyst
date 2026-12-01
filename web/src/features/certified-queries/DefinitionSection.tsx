import {
  AppLink,
  CodeBlock,
  FactList,
  Timestamp,
  type Fact,
  useSectionSubheadingTag,
} from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { metricPath } from '../metrics/url'
import { declarationsOf, describeDeclaration } from './state'
import type { CertifiedQueryDetail } from './types'

export function DefinitionSection({ row }: { row: CertifiedQueryDetail }) {
  const Subheading = useSectionSubheadingTag()
  const params = declarationsOf(row.parameters)
  const facts: Fact[] = [
    { label: 'Question', value: row.question },
    {
      label: 'Metric',
      value: row.metric_id ? (
        <AppLink href={metricPath(row.metric_id)}>{row.metric_id}</AppLink>
      ) : (
        ''
      ),
    },
    {
      label: 'Owner',
      value: row.owner
        ? personLabel({ id: row.owner.user_id, email: row.owner.email })
        : 'No owner',
      title: row.owner?.email ? undefined : row.owner?.user_id,
    },
    {
      label: 'Created by',
      value: personLabel({ id: row.created_by, email: row.created_by_email }),
      title: row.created_by_email ? undefined : row.created_by,
    },
    { label: 'Updated', value: row.updated_at ? <Timestamp value={row.updated_at} /> : '' },
  ].filter((fact) => fact.value !== '')
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList facts={facts} />
      <Subheading className="tw:text-sm section-subheading">SQL</Subheading>
      <CodeBlock code={row.sql} label="SQL of the certified query" />
      <Subheading className="tw:text-sm section-subheading">Parameters</Subheading>
      {params.length === 0 ? (
        <p>This query takes no parameters.</p>
      ) : (
        <FactList
          facts={params.map((spec) => ({
            label: spec.name,
            value: describeDeclaration(spec),
            key: spec.name,
          }))}
        />
      )}
    </div>
  )
}
