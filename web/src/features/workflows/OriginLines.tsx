import { Fragment } from 'react'
import { fieldOriginLines } from './present'
import type { FieldOrigin } from './types'

export const ORIGINS_LABEL = 'Where the values come from'

export function OriginLines({ origins }: { origins: readonly FieldOrigin[] }) {
  return (
    <>
      {fieldOriginLines(origins).map((line, index) => (
        <Fragment key={line}>
          {index > 0 && <br />}
          {line}
        </Fragment>
      ))}
    </>
  )
}
