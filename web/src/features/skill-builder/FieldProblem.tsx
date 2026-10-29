import { FormGroup } from '@keboola/design'
import type { ProblemField, Problems } from './problems'
import { problemText } from './problemText'

export function FieldProblem({
  problems,
  field,
}: {
  problems: Problems | null
  field: ProblemField
}) {
  const text = problemText(problems, field)
  if (!text) return null
  return <FormGroup.Error>{text}</FormGroup.Error>
}
