import { useAppForm } from '@keboola/design'
import { useCallback, useRef } from 'react'
import { useFormValues } from './useFormValues'

/**
 * A DS form that posts natively to a server auth route once its fields validate.
 *
 * - Spread `formProps` on `form.FormBody`; the browser then navigates to the server's answer.
 * - `values` ride along as hidden fields (e.g. `next`).
 */
export function useNativeForm<TValues extends Record<string, string>>({
  action,
  label,
  defaultValues,
  values = {},
}: {
  action: string
  label: string
  defaultValues: TValues
  values?: Record<string, string>
}) {
  const element = useRef<HTMLFormElement | null>(null)
  const attachValues = useFormValues(values)
  const ref = useCallback(
    (node: HTMLFormElement | null) => {
      element.current = node
      return attachValues(node)
    },
    [attachValues],
  )
  const form = useAppForm({ defaultValues, onSubmit: () => element.current?.submit() })
  return {
    form,
    formProps: { ref, method: 'POST', action, 'aria-label': label, className: 'tw:w-full' },
  } as const
}

export function requiredText(message: string) {
  return ({ value }: { value: string }) => (value.trim() ? undefined : message)
}
