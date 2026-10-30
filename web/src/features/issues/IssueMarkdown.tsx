import { Component, memo, useMemo } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { Markdown, OffOriginImage, isOffOrigin } from '../../patterns/markdown'
import remarkBreaks from 'remark-breaks'
import { ExpandableImage } from '../../patterns'
import { focusableTablesRemarkPlugin, visit, type MdNode } from '../../patterns/prose'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { limitMarkdown, remarkBoundNesting, remarkLiteralInline } from './markdownLimits'
import { PLAIN_BODY, PLAIN_BODY_NOTE } from './styles'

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

function remarkLinkedImagesStayPlain() {
  return (tree: MdNode) => {
    visit(tree, (link) => {
      if (link.type !== 'link' && link.type !== 'linkReference') return
      visit(link, (node) => {
        if (!IMAGE_TYPES.has(node.type)) return
        node.data = { ...node.data, hProperties: { ...node.data?.hProperties, [LINKED]: '' } }
      })
    })
  }
}

const REMARK_PLUGINS: NonNullable<MarkdownProps['remarkPlugins']> = [
  remarkBoundNesting,
  remarkBreaks,
  remarkDiagramFencesStayCode,
  remarkLinkedImagesStayPlain,
  focusableTablesRemarkPlugin,
]

const LITERAL_INLINE_REMARK_PLUGINS: NonNullable<MarkdownProps['remarkPlugins']> = [
  ...REMARK_PLUGINS,
  remarkLiteralInline,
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
  if (typeof src === 'string' && src !== '' && isOffOrigin(src)) {
    return linked === undefined ? <OffOriginImage src={src} alt={alt} /> : <>{alt || src}</>
  }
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

class PlainTextOnError extends Component<
  { source: string; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: unknown) {
    const { reportError } = window as Partial<Pick<Window, 'reportError'>>
    if (reportError) {
      reportError.call(window, error)
      return
    }
    window.dispatchEvent(
      new ErrorEvent('error', {
        error,
        message: error instanceof Error ? error.message : String(error),
      }),
    )
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div>
        <p style={PLAIN_BODY}>{this.props.source}</p>
        <p style={PLAIN_BODY_NOTE}>Shown without formatting.</p>
      </div>
    )
  }
}

export const IssueMarkdown = memo(function IssueMarkdown({
  children,
  components,
}: {
  children: string
  components?: Components
}) {
  const { source, literalInline } = useMemo(() => limitMarkdown(children), [children])
  const remarkPlugins = literalInline ? LITERAL_INLINE_REMARK_PLUGINS : REMARK_PLUGINS
  return (
    <PlainTextOnError key={children} source={children}>
      <Markdown remarkPlugins={remarkPlugins} components={{ ...ISSUE_COMPONENTS, ...components }}>
        {source}
      </Markdown>
    </PlainTextOnError>
  )
})
