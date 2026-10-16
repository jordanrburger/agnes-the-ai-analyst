import { useAppForm } from '@keboola/design'
import { useCallback, useRef, type CSSProperties, type ReactNode } from 'react'
import { useFormValues } from './useFormValues'

export interface NativeFormProps {
  action: string
  label: string
  values?: Record<string, string>
  style?: CSSProperties
  children: ReactNode
}

export function NativeForm({ action, label, values = {}, style, children }: NativeFormProps) {
  const element = useRef<HTMLFormElement | null>(null)
  const attachValues = useFormValues(values)
  const ref = useCallback(
    (node: HTMLFormElement | null) => {
      element.current = node
      return attachValues(node)
    },
    [attachValues],
  )
  const form = useAppForm({ onSubmit: () => element.current?.submit() })
  return (
    <form.AppForm>
      <form.FormBody
        ref={ref}
        method="POST"
        action={action}
        aria-label={label}
        className="login-form"
        style={style}
      >
        {children}
      </form.FormBody>
    </form.AppForm>
  )
}
