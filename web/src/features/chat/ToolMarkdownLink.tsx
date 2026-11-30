import type { ComponentProps } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

type ToolMarkdownLinkProps = ComponentProps<'a'> & { node?: unknown }

export const ToolMarkdownLink = ({
  node: _node,
  href,
  target: _target,
  className,
  children,
  ...rest
}: ToolMarkdownLinkProps) =>
  href ? (
    <AppLink href={href} external className={className ?? TEXT_LINK} {...rest}>
      {children}
    </AppLink>
  ) : (
    <>{children}</>
  )
