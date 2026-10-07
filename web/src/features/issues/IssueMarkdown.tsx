import { memo, useMemo } from 'react'
import type { ComponentProps } from 'react'
import { DIAGRAM_LANGUAGES, Markdown } from '@keboola/design'
import remarkBreaks from 'remark-breaks'

type MarkdownProps = ComponentProps<typeof Markdown>
type Components = NonNullable<MarkdownProps['components']>
type RemarkPlugins = NonNullable<MarkdownProps['remarkPlugins']>

type MdastNode = { type: string; lang?: string | null; children?: MdastNode[] }

function remarkDiagramFencesStayCode() {
  return (tree: MdastNode) => {
    const pending: MdastNode[] = [tree]
    for (let node = pending.pop(); node; node = pending.pop()) {
      if (node.type === 'code' && node.lang && DIAGRAM_LANGUAGES.includes(node.lang)) {
        node.lang = null
      }
      for (const child of node.children ?? []) pending.push(child)
    }
  }
}

const REMARK_PLUGINS: RemarkPlugins = [remarkBreaks, remarkDiagramFencesStayCode]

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
  const merged = useMemo(
    () => (components ? { ...ISSUE_COMPONENTS, ...components } : ISSUE_COMPONENTS),
    [components],
  )
  return (
    <Markdown remarkPlugins={REMARK_PLUGINS} components={merged}>
      {children}
    </Markdown>
  )
})
