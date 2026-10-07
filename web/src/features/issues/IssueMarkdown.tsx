import { memo } from 'react'
import type { ComponentProps } from 'react'
import { DIAGRAM_LANGUAGES, Markdown } from '@keboola/design'
import remarkBreaks from 'remark-breaks'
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

const REMARK_PLUGINS: NonNullable<MarkdownProps['remarkPlugins']> = [
  remarkBreaks,
  remarkDiagramFencesStayCode,
]

const ISSUE_COMPONENTS: Components = {
  code({ node: _node, ...rest }) {
    return <code {...rest} />
  },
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
