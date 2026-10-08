import { setServerFieldErrors, setSubmitError } from '@keboola/design'
import { ApiError } from '../../api/errors'

type FormApi = Parameters<typeof setSubmitError>[0]

export const BRANCH_REF_EXCLUSIVE = 'Branch and ref are mutually exclusive — set only one'

export function requiredText(message: string) {
  return ({ value }: { value: string }) => (value.trim() ? undefined : message)
}

export function reportSubmitError(
  formApi: FormApi,
  fieldNames: ReadonlySet<string>,
  error: unknown,
): void {
  const reported = error instanceof ApiError ? error.fieldErrors : []
  const mapped = reported.filter((e) => fieldNames.has(e.field))
  if (mapped.length > 0) setServerFieldErrors(formApi, mapped)
  if (mapped.length < reported.length || mapped.length === 0) {
    setSubmitError(formApi, error instanceof Error ? error.message : String(error))
  }
}
