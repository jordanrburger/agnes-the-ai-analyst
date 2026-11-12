import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'truncated-text-can-be-read'

export const TRUNCATES = /(^|[\s"'`])tw[:](truncate|line-clamp-\d)(?=[\s"'`]|$)/

export interface Finding {
  what: string
  line: number
}

export function unreadableTruncations(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head && /^([a-z]|AppLink$)/.test(head.tagName.getText(sf))) {
      const attrs = new Map(
        head.attributes.properties.flatMap((a) =>
          ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
        ),
      )
      const className = attrs.get('className')?.initializer?.getText(sf) ?? ''
      if (TRUNCATES.test(className) && !attrs.has('title') && !attrs.has('aria-label'))
        found.push({
          what: `<${head.tagName.getText(sf)}> cut with an ellipsis and no title`,
          line: sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1,
        })
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (/tw[:](truncate|line-clamp)/.test(source) ? unreadableTruncations(source) : []).map(
    (o) => ({ line: o.line, what: o.what }),
  )
}
