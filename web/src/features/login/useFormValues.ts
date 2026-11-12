import { useCallback, useRef } from 'react'

export function useFormValues(values: Record<string, string>) {
  const latest = useRef(values)
  latest.current = values
  return useCallback((form: HTMLFormElement | null) => {
    if (!form) return
    const add = (event: FormDataEvent) => {
      for (const [key, value] of Object.entries(latest.current)) event.formData.set(key, value)
    }
    form.addEventListener('formdata', add)
    return () => form.removeEventListener('formdata', add)
  }, [])
}
