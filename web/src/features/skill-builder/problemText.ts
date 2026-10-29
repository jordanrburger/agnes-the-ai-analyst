import type { ProblemField, Problems } from './problems'

export function problemText(problems: Problems | null, field: ProblemField): string {
  return (problems?.list ?? [])
    .filter((problem) => problem.field === field)
    .map((problem) => problem.detail || problem.text)
    .join(' ')
}
