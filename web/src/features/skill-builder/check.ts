import type { BundleComponent, MarkdownDryRun } from './api'
import type { FieldIssue } from './problems'

export interface CheckResult {
  fields: FieldIssue[]
  lint: MarkdownDryRun['lint']
  inline: MarkdownDryRun['inline']
  components: BundleComponent[]
}

export const emptyCheck = (): CheckResult => ({
  fields: [],
  lint: null,
  inline: null,
  components: [],
})

export interface CheckRow {
  severity: string
  message: string
  doc?: string
}

const INLINE_PHASES = ['manifest', 'content', 'static_security', 'quality'] as const

export function checkRows(result: CheckResult, label: (field: string) => string): CheckRow[] {
  const rows: CheckRow[] = result.fields.map((field) => ({
    severity: 'fail',
    message: `${label(field.field)} — ${field.message}`,
  }))
  for (const finding of result.lint?.findings ?? [])
    rows.push({
      severity: finding.severity || 'note',
      message: finding.message ?? '',
      doc: finding.doc_url ?? undefined,
    })
  for (const component of result.components) {
    const name = `${component.type || 'file'}${component.name ? ` · ${component.name}` : ''}`
    const issues = (component.issues ?? []).map(String)
    rows.push({
      severity: component.ok ? 'ok' : 'fail',
      message: issues.length ? `${name} — ${issues.join('; ')}` : name,
    })
  }
  for (const phase of INLINE_PHASES) {
    const check = result.inline?.[phase]
    for (const issue of check?.issues ?? [])
      rows.push({
        severity: check?.status === 'pass' ? 'note' : check?.status || 'note',
        message: issue.hint || issue.code || phase,
      })
  }
  return rows
}

export const notesIn = (rows: readonly CheckRow[]) =>
  rows.filter((row) => row.severity !== 'ok').length
