import { Markdown as DesignMarkdown } from '@keboola/design'
import { useMemo, type ComponentProps } from 'react'
import { visit, type MdNode } from './prose'

type BlockProps = ComponentProps<typeof DesignMarkdown.Block>
type MarkdownProps = ComponentProps<typeof DesignMarkdown>
type Components = NonNullable<BlockProps['components']>
type RemarkPlugins = NonNullable<BlockProps['remarkPlugins']>

export const LINKED_IMAGE = 'data-linked'

const IMAGE_TYPES = new Set(['image', 'imageReference'])

const ANCHORED_TYPES = new Set(['link', 'linkReference', 'heading'])

export function remarkLinkedImages() {
  return (tree: MdNode) => {
    visit(tree, (link) => {
      if (!ANCHORED_TYPES.has(link.type)) return
      visit(link, (node) => {
        if (!IMAGE_TYPES.has(node.type)) return
        node.data = { ...node.data, hProperties: { ...node.data?.hProperties, [LINKED_IMAGE]: '' } }
      })
    })
  }
}

export function isOffOrigin(url: string): boolean {
  try {
    return new URL(url, window.location.href).origin !== window.location.origin
  } catch {
    return true
  }
}

export function OffOriginImage({
  src,
  alt,
  linked,
}: {
  src: string
  alt?: string
  linked?: boolean
}) {
  if (linked) return <>{alt || src}</>
  return (
    <a href={src} target="_blank" rel="noopener noreferrer">
      {alt || src}
    </a>
  )
}

export function sameOriginImageRenderer({ src, alt }: { src: string; alt: string }) {
  if (src !== '' && isOffOrigin(src)) return <OffOriginImage src={src} alt={alt} />
  return <img src={src} alt={alt} />
}

type ImageProps = ComponentProps<'img'> & { node?: unknown; [LINKED_IMAGE]?: string }

function SameOriginImage({ node: _node, src, [LINKED_IMAGE]: linked, ...rest }: ImageProps) {
  if (typeof src === 'string' && src !== '' && isOffOrigin(src)) {
    return <OffOriginImage src={src} alt={rest.alt} linked={linked !== undefined} />
  }
  return <img src={src} {...rest} />
}

function useSameOriginImages(components?: Components, remarkPlugins?: RemarkPlugins) {
  const guarded = useMemo(() => ({ img: SameOriginImage, ...components }), [components])
  const plugins = useMemo(() => [...(remarkPlugins ?? []), remarkLinkedImages], [remarkPlugins])
  return { components: guarded, remarkPlugins: plugins }
}

function MarkdownBlock({ components, remarkPlugins, ...rest }: BlockProps) {
  return <DesignMarkdown.Block {...rest} {...useSameOriginImages(components, remarkPlugins)} />
}

export function Markdown({ components, remarkPlugins, ...rest }: MarkdownProps) {
  return <DesignMarkdown {...rest} {...useSameOriginImages(components, remarkPlugins)} />
}

Markdown.Root = DesignMarkdown.Root
Markdown.Block = MarkdownBlock
