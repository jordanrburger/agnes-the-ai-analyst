import { Button } from '@keboola/design'
import { Copy } from '@keboola/design/icons'
import type { ComponentProps } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { copyText } from '../../patterns/useCopy'
import type { BlockComponents } from './SealedBlock'

type LinkProps = ComponentProps<'a'> & { node?: unknown }

export const AnswerLink = ({
  children,
  href,
  node: _node,
  target: _target,
  ...rest
}: LinkProps) => {
  if (!href) return <span {...rest}>{children}</span>
  const external = /^https?:\/\//.test(href)
  if (!external) {
    return (
      <AppLink href={href} {...rest}>
        {children}
      </AppLink>
    )
  }
  return (
    <span className="chat-link">
      <AppLink href={href} external externalMark={false} {...rest}>
        {children}
      </AppLink>
      <Button
        variant="invisible"
        size="icon-2xs"
        className="chat-link__copy"
        aria-label="Copy link"
        onClick={() => void copyText(href, { copied: 'Link copied' })}
      >
        <Copy aria-hidden />
      </Button>
    </span>
  )
}

export const ANSWER_COMPONENTS: BlockComponents = { a: AnswerLink }
