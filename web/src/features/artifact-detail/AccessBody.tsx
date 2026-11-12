import type { ReactNode } from 'react'

export interface AccessBodyProps {
  inlineSharing: boolean
  editor: ReactNode
  classic: ReactNode
  transfer: ReactNode
}

export function AccessBody({ inlineSharing, editor, classic, transfer }: AccessBodyProps) {
  return (
    <>
      {inlineSharing ? editor : classic}
      {transfer}
    </>
  )
}
