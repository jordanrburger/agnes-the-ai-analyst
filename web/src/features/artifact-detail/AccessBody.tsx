import type { ReactNode } from 'react'

export interface AccessBodyProps {
  inlineSharing: boolean
  editor: ReactNode
  classic: ReactNode
  transfer: ReactNode
  guests?: ReactNode
}

export function AccessBody({ inlineSharing, editor, classic, transfer, guests }: AccessBodyProps) {
  return (
    <>
      {inlineSharing ? editor : classic}
      {guests}
      {transfer}
    </>
  )
}
