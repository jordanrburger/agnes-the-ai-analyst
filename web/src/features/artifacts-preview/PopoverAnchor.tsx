import type { ComponentPropsWithoutRef } from 'react'

export function PopoverAnchor(props: ComponentPropsWithoutRef<'span'>) {
  return (
    <span
      {...props}
      aria-hidden="true"
      style={{ position: 'absolute', right: 0, bottom: 0, width: 0, height: 0 }}
    />
  )
}
