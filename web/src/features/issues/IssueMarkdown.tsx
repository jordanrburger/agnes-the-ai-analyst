import { memo } from 'react'
import type { ComponentProps } from 'react'
import { DIAGRAM_LANGUAGES, Markdown } from '@keboola/design'
import remarkBreaks from 'remark-breaks'
import { ExpandableImage } from '../../patterns'
import { visit, type MdNode } from '../../patterns/prose'

type MarkdownProps = ComponentProps<typeof Markdown>
export type Components = NonNullable<MarkdownProps['components']>

function remarkDiagramFencesStayCode() {
  return (tree: MdNode) => {
    visit(tree, (node) => {
      if (node.type === 'code' && node.lang && DIAGRAM_LANGUAGES.includes(node.lang)) {
        node.lang = null
      }
    })
  }
}

const LINKED = 'data-linked'

const IMAGE_TYPES = new Set(['image', 'imageReference'])

function markImages(link: MdNode) {
  visit(link, (node) => {
    if (!IMAGE_TYPES.has(node.type)) return
    node.data = { ...node.data, hProperties: { ...node.data?.hProperties, [LINKED]: '' } }
  })
}

function remarkLinkedImagesStayPlain() {
  return (tree: MdNode) => {
    visit(tree, (node) => {
      if (node.type === 'link' || node.type === 'linkReference') markImages(node)
    })
  }
}

const REMARK_PLUGINS: NonNullable<MarkdownProps['remarkPlugins']> = [
  remarkBreaks,
  remarkDiagramFencesStayCode,
  remarkLinkedImagesStayPlain,
]

type ImageProps = ComponentProps<'img'> & { [LINKED]?: string }

export function IssueImage({
  src,
  alt,
  title,
  node: _node,
  [LINKED]: linked,
  ...rest
}: ImageProps & { node?: unknown }) {
  if (typeof src !== 'string' || src === '' || linked !== undefined) {
    return <img src={src} alt={alt} title={title} {...rest} />
  }
  return <ExpandableImage src={src} alt={alt ?? ''} title={title} />
}

const ISSUE_COMPONENTS: Components = {
  code({ node: _node, ...rest }) {
    return <code {...rest} />
  },
  img: IssueImage,
}

export const IssueMarkdown = memo(function IssueMarkdown({
  children,
  components,
}: {
  children: string
  components?: Components
}) {
  return (
    <Markdown remarkPlugins={REMARK_PLUGINS} components={{ ...ISSUE_COMPONENTS, ...components }}>
      {children}
    </Markdown>
  )
})
