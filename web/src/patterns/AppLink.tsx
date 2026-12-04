import { useRouter } from '@tanstack/react-router'
import { ExternalLink } from '@keboola/design/icons'
import type { AnchorHTMLAttributes, MouseEvent, ReactNode, Ref } from 'react'
import type { RouterContext } from '../router'
import { leavesShell } from '../routePattern'

export type AppLinkProps = Omit<
  AnchorHTMLAttributes<HTMLAnchorElement>,
  'href' | 'children' | 'target'
> & {
  href: string
  children?: ReactNode
  ref?: Ref<HTMLAnchorElement>
  external?: boolean
  externalMark?: boolean
  inText?: boolean
}

function withMark(children: ReactNode, mark: ReactNode): ReactNode {
  const parts = Array.isArray(children) ? [...(children as ReactNode[])] : [children]
  const last = parts.at(-1)
  if (typeof last !== 'string' || last.length === 0)
    return (
      <>
        {children}
        <span className="app-link__mark">{mark}</span>
      </>
    )
  const chars = Array.from(last)
  const tail = chars.pop()
  return (
    <>
      {parts.slice(0, -1)}
      {chars.join('')}
      <span className="app-link__mark">
        {tail}
        {mark}
      </span>
    </>
  )
}

export function AppLink({
  href,
  children,
  onClick: onClickProp,
  external = false,
  externalMark = true,
  inText = false,
  ...rest
}: AppLinkProps) {
  const router = useRouter({ warn: false }) as ReturnType<typeof useRouter> | undefined
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    onClickProp?.(e)
    if (!router) return
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
      return
    if (external || rest.download !== undefined) return
    const context = router.options.context as Partial<RouterContext> | undefined
    const bootstrap = context?.bootstrap
    if (
      bootstrap &&
      leavesShell(bootstrap.routes, bootstrap.route, href, context.embedded === true)
    )
      return
    e.preventDefault()
    router.history.push(href)
  }
  if (external) {
    const label = rest['aria-label']
    const mark = externalMark ? (
      <ExternalLink aria-hidden size={12} className="app-link__external" />
    ) : null
    return (
      <a
        {...rest}
        aria-label={label && !/\bnew tab\b/i.test(label) ? `${label} (opens in a new tab)` : label}
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        data-in-text={inText || undefined}
        onClick={onClick}
      >
        {mark && inText ? (
          withMark(children, mark)
        ) : (
          <>
            {children}
            {mark}
          </>
        )}
        <span className="tw:sr-only"> (opens in a new tab)</span>
      </a>
    )
  }
  return (
    <a href={href} onClick={onClick} {...rest}>
      {children}
    </a>
  )
}
