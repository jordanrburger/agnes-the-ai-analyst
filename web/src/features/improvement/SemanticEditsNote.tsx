import { Fragment } from 'react'
import { AppLink, Note } from '../../patterns'
import type { SemanticEditLink } from './semanticEdits'

export const SemanticEditsNote = ({ links }: { links: SemanticEditLink[] }) =>
  links.length === 0 ? null : (
    <Note tone="neutral">
      {links.map((link, index) => (
        <Fragment key={link.href}>
          {index > 0 ? ' · ' : null}
          <AppLink href={link.href}>{link.label}</AppLink>
        </Fragment>
      ))}
    </Note>
  )
