import { AppLink } from '../../../patterns/AppLink'
import { useRouter } from '@tanstack/react-router'
import type { MouseEvent, ReactNode } from 'react'

export interface SpaLinkProps {
  href: string
  title?: string
  className?: string
  children: ReactNode
}

export function SpaLink({ href, title, className, children }: SpaLinkProps) {
  const router = useRouter()
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
      return
    event.preventDefault()
    void router.navigate({ href })
  }
  return (
    <AppLink href={href} title={title} className={className} onClick={onClick}>
      {children}
    </AppLink>
  )
}
