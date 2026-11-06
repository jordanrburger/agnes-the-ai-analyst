import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'exceptions-carry-marks'

export const SETTLED = new Set(['ready', 'scheduled', 'stopped', 'nothing-new'])

export function loudCells(source: string): number[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const lines: number[] = []
  const visit = (node: ts.Node, inCell: boolean): void => {
    const cell = inCell || (ts.isPropertyAssignment(node) && node.name.getText(sf) === 'cell')
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (cell && head && head.tagName.getText(sf) === 'StatusMark') {
      const attrs = new Map(
        head.attributes.properties.flatMap((a) =>
          ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
        ),
      )
      const tone = attrs.get('tone')?.initializer
      const literal = tone && ts.isStringLiteral(tone) ? tone.text : null
      if (!attrs.has('quiet') && !attrs.has('bare') && (literal === null || SETTLED.has(literal)))
        lines.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    }
    ts.forEachChild(node, (child) => visit(child, cell))
  }
  visit(sf, false)
  return lines
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (source.includes('<StatusMark') ? loudCells(source) : []).map((line) => ({
    line,
    what: 'a settled row carries a status mark',
  }))
}
