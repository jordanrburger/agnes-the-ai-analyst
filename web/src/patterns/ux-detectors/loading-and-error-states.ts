import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'loading-and-error-states'

export const OWN_LOADERS = new Set(['Skeleton', 'DotsLoader', 'Spinner', 'Loader'])

export interface Finding {
  what: string
  line: number
}

export function looseStates(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head) {
      const tag = head.tagName.getText(sf)
      const line = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
      if (OWN_LOADERS.has(tag)) found.push({ what: `its own <${tag}>`, line })
      if (tag === 'StateView') {
        const attrs = new Map(
          head.attributes.properties.flatMap((a) =>
            ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
          ),
        )
        const state = attrs.get('state')?.initializer
        if (state && ts.isStringLiteral(state) && state.text === 'failed' && !attrs.has('action'))
          found.push({ what: 'a failed StateView with no Try again', line })
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return looseStates(source).map((o) => ({ line: o.line, what: o.what }))
}
