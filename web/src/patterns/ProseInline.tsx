import { TooltipProvider } from '@keboola/design'
import { Markdown } from './markdown'
import type { ComponentProps, ReactNode } from 'react'
import './patterns.css'
import './ProseView.css'

type MarkdownComponents = NonNullable<ComponentProps<typeof Markdown>['components']>

function Strong({ children }: { children?: ReactNode }) {
  return (
    <p>
      <strong>{children}</strong>
    </p>
  )
}

function AltText({ alt }: { alt?: string }) {
  return alt ? <>{alt}</> : null
}

function ExternalLink({ href, children }: { href?: string; children?: ReactNode }) {
  if (!href) return <>{children}</>
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  )
}

const INLINE_COMPONENTS: MarkdownComponents = {
  h1: Strong,
  h2: Strong,
  h3: Strong,
  h4: Strong,
  h5: Strong,
  h6: Strong,
  img: AltText,
  a: ExternalLink,
}

const INLINE_WITH_IMAGES: MarkdownComponents = Object.fromEntries(
  Object.entries(INLINE_COMPONENTS).filter(([name]) => name !== 'img'),
)

export interface ProseInlineProps {
  source: string
  sameOriginImages?: boolean
  fill?: boolean
}

export function ProseInline({ source, sameOriginImages = false, fill = false }: ProseInlineProps) {
  const className = [
    'prose-view__inline-body',
    sameOriginImages ? 'prose-view__inline-body--images' : null,
    fill ? 'prose-view__inline-body--fill' : null,
  ]
    .filter(Boolean)
    .join(' ')
  return (
    <TooltipProvider>
      <div className={className}>
        <Markdown components={sameOriginImages ? INLINE_WITH_IMAGES : INLINE_COMPONENTS}>
          {source}
        </Markdown>
      </div>
    </TooltipProvider>
  )
}
