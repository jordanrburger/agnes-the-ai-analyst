import { Markdown as DesignMarkdown } from '@keboola/design'
import { useMemo, type ComponentProps } from 'react'

type BlockProps = ComponentProps<typeof DesignMarkdown.Block>
type MarkdownProps = ComponentProps<typeof DesignMarkdown>
type Components = NonNullable<BlockProps['components']>

export function isOffOrigin(url: string): boolean {
  try {
    return new URL(url, window.location.href).origin !== window.location.origin
  } catch {
    return true
  }
}

export function OffOriginImage({ src, alt }: { src: string; alt?: string }) {
  return (
    <a href={src} target="_blank" rel="noopener noreferrer">
      {alt || src}
    </a>
  )
}

function SameOriginImage({
  node: _node,
  src,
  ...rest
}: ComponentProps<'img'> & { node?: unknown }) {
  if (typeof src === 'string' && src !== '' && isOffOrigin(src)) {
    return <OffOriginImage src={src} alt={rest.alt} />
  }
  return <img src={src} {...rest} />
}

function useSameOriginImages(components?: Components): Components {
  return useMemo(() => ({ img: SameOriginImage, ...components }), [components])
}

function MarkdownBlock({ components, ...rest }: BlockProps) {
  return <DesignMarkdown.Block {...rest} components={useSameOriginImages(components)} />
}

export function Markdown({ components, ...rest }: MarkdownProps) {
  return <DesignMarkdown {...rest} components={useSameOriginImages(components)} />
}

Markdown.Root = DesignMarkdown.Root
Markdown.Block = MarkdownBlock
