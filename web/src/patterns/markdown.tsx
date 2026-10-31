import { Markdown as DesignMarkdown } from '@keboola/design'
import { useMemo, type ComponentProps, type ReactElement } from 'react'
import { visit, type MdNode } from './prose'

type BlockProps = ComponentProps<typeof DesignMarkdown.Block>
type MarkdownProps = ComponentProps<typeof DesignMarkdown>
type Components = NonNullable<BlockProps['components']>
type RemarkPlugins = NonNullable<BlockProps['remarkPlugins']>

export const LINKED_IMAGE = 'data-linked'

const IMAGE_TYPES = new Set(['image', 'imageReference'])

function markImagesInside(types: Set<string>): () => (tree: MdNode) => void {
  return () => (tree: MdNode) => {
    visit(tree, (parent) => {
      if (!types.has(parent.type)) return
      visit(parent, (node) => {
        if (!IMAGE_TYPES.has(node.type)) return
        node.data = { ...node.data, hProperties: { ...node.data?.hProperties, [LINKED_IMAGE]: '' } }
      })
    })
  }
}

export const remarkLinkedImages = markImagesInside(new Set(['link', 'linkReference']))

export const remarkHeadingImages = markImagesInside(new Set(['heading']))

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
  asText,
}: {
  src: string
  alt?: string
  asText?: boolean
}): ReactElement {
  if (asText) return <>{alt || src}</>
  return (
    <a href={src} target="_blank" rel="noopener noreferrer">
      {alt || src}
    </a>
  )
}

export function sameOriginImageRenderer({ src, alt }: { src: string; alt: string }): ReactElement {
  if (src !== '' && isOffOrigin(src)) return <OffOriginImage src={src} alt={alt} asText />
  return <img src={src} alt={alt} />
}

type ImageProps = ComponentProps<'img'> & { node?: unknown; [LINKED_IMAGE]?: string }

function SameOriginImage({
  node: _node,
  src,
  [LINKED_IMAGE]: linked,
  ...rest
}: ImageProps): ReactElement {
  if (typeof src === 'string' && src !== '' && isOffOrigin(src)) {
    return <OffOriginImage src={src} alt={rest.alt} asText={linked !== undefined} />
  }
  return <img src={src} {...rest} />
}

function useSameOriginImages(components?: Components, remarkPlugins?: RemarkPlugins) {
  const guarded = useMemo(() => ({ img: SameOriginImage, ...components }), [components])
  const plugins = useMemo(() => [...(remarkPlugins ?? []), remarkLinkedImages], [remarkPlugins])
  return { components: guarded, remarkPlugins: plugins }
}

function MarkdownBlock({ components, remarkPlugins, ...rest }: BlockProps): ReactElement {
  return <DesignMarkdown.Block {...rest} {...useSameOriginImages(components, remarkPlugins)} />
}

export function Markdown({ components, remarkPlugins, ...rest }: MarkdownProps): ReactElement {
  return <DesignMarkdown {...rest} {...useSameOriginImages(components, remarkPlugins)} />
}

Markdown.Root = DesignMarkdown.Root
Markdown.Block = MarkdownBlock
