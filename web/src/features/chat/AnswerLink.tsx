import { Button, HoverCard } from '@keboola/design'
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
    <HoverCard openDelay={300} closeDelay={150}>
      <HoverCard.Trigger asChild>
        <AppLink href={href} external externalMark={false} {...rest}>
          {children}
        </AppLink>
      </HoverCard.Trigger>
      <HoverCard.Content side="top" align="start" sideOffset={4} className="tw:p-1">
        <Button
          variant="invisible"
          size="small"
          onClick={() => void copyText(href, { copied: 'Link copied' })}
        >
          <Copy aria-hidden size={13} />
          Copy link
        </Button>
      </HoverCard.Content>
    </HoverCard>
  )
}

export const ANSWER_COMPONENTS: BlockComponents = { a: AnswerLink }
