import { useRouter } from '@tanstack/react-router'
import type { MouseEvent, ReactNode } from 'react'

export function AppLink({
  href,
  className,
  children,
  onClick: onClickProp,
  ...rest
}: {
  href: string
  className?: string
  children: ReactNode
  onClick?: (e: MouseEvent<HTMLAnchorElement>) => void
  'aria-current'?: 'page' | 'true' | undefined
  'aria-label'?: string
  title?: string
}) {
  const router = useRouter()
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    onClickProp?.(e)
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
      return
    e.preventDefault()
    router.history.push(href)
  }
  return (
    <a href={href} className={className} onClick={onClick} {...rest}>
      {children}
    </a>
  )
}
