import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'disabled-says-why'

export const ACTION_TAG = /(^button$|Button$|^(DropdownMenu|ContextMenu|Menu)\.Item$)/

export const TITLE_SHOWS = /(^button$|\.Item$)/

export const IN_PROGRESS = new RegExp(
  [
    'accepting',
    'activating',
    'adding',
    'analysing',
    'analyzing',
    'answering',
    'applying',
    'approving',
    'archiving',
    'asking',
    'attaching',
    'auditing',
    'binding',
    'building',
    'busy',
    'calling',
    'canceling',
    'cancelling',
    'charging',
    'checking',
    'claiming',
    'cloning',
    'committing',
    'compiling',
    'connecting',
    'copying',
    'counting',
    'creating',
    'deactivating',
    'deciding',
    'declining',
    'deleting',
    'demoting',
    'deploying',
    'detaching',
    'disabling',
    'discarding',
    'dismissing',
    'downloading',
    'duplicating',
    'enabling',
    'ending',
    'exporting',
    'fetching',
    'forking',
    'freezing',
    'generating',
    'granting',
    'importing',
    'installing',
    'introspecting',
    'inviting',
    'joining',
    'launching',
    'leaving',
    'linking',
    'loading',
    'materializing',
    'merging',
    'moving',
    'muting',
    'pausing',
    'paying',
    'pending',
    'posting',
    'preparing',
    'probing',
    'promoting',
    'publishing',
    'pulling',
    'pushing',
    'rebasing',
    'reconciling',
    'recording',
    'recounting',
    'refreshing',
    'refunding',
    'registering',
    'regenerating',
    'reindexing',
    'rejecting',
    'removing',
    'renaming',
    'replying',
    'reporting',
    'requesting',
    'resetting',
    'resolving',
    'restoring',
    'resuming',
    'retrying',
    'reverting',
    'revoking',
    'rotating',
    'running',
    'saving',
    'scanning',
    'scheduling',
    'sending',
    'settling',
    'sharing',
    'signing',
    'starting',
    'stopping',
    'submitting',
    'subscribing',
    'summarising',
    'summarizing',
    'switching',
    'syncing',
    'tagging',
    'testing',
    'toggling',
    'transcribing',
    'transferring',
    'triggering',
    'undeploying',
    'unfreezing',
    'uninstalling',
    'unlinking',
    'unsubscribing',
    'updating',
    'uploading',
    'verifying',
    'waking',
    'working',
  ].join('|'),
  'i',
)

export interface Offender {
  tag: string
  line: number
}

export function inProgressOnly(expr: ts.Expression): boolean {
  if (ts.isParenthesizedExpression(expr)) return inProgressOnly(expr.expression)
  if (ts.isBinaryExpression(expr)) {
    if (expr.operatorToken.kind === ts.SyntaxKind.BarBarToken)
      return inProgressOnly(expr.left) && inProgressOnly(expr.right)
    if (expr.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)
      return inProgressOnly(expr.left) || inProgressOnly(expr.right)
    if (
      expr.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken ||
      expr.operatorToken.kind === ts.SyntaxKind.EqualsEqualsToken ||
      expr.operatorToken.kind === ts.SyntaxKind.ExclamationEqualsEqualsToken ||
      expr.operatorToken.kind === ts.SyntaxKind.ExclamationEqualsToken
    )
      return (
        inProgressOnly(expr.left) ||
        (ts.isStringLiteral(expr.right) && IN_PROGRESS.test(expr.right.text))
      )
    return false
  }
  if (ts.isCallExpression(expr)) {
    const callee = expr.expression
    if (ts.isPropertyAccessExpression(callee) && callee.name.text === 'includes')
      return inProgressOnly(callee.expression)
    return inProgressOnly(callee)
  }
  if (ts.isIdentifier(expr)) return IN_PROGRESS.test(expr.text)
  if (ts.isPropertyAccessExpression(expr)) return IN_PROGRESS.test(expr.name.text)
  return false
}

export function disabledWithoutReason(source: string): Offender[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const offenders: Offender[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxElement(node)
      ? node.openingElement
      : ts.isJsxSelfClosingElement(node)
        ? node
        : undefined
    if (head && ACTION_TAG.test(head.tagName.getText(sf))) {
      const attrs = new Map(
        head.attributes.properties.flatMap((a) =>
          ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
        ),
      )
      const disabled = attrs.get('disabled')
      const explained =
        attrs.has('disabledReason') ||
        (TITLE_SHOWS.test(head.tagName.getText(sf)) && attrs.has('title'))
      if (disabled && !explained) {
        const init = disabled.initializer
        const expr = init && ts.isJsxExpression(init) ? init.expression : undefined
        const literalFalse = expr?.kind === ts.SyntaxKind.FalseKeyword
        if (!literalFalse && !(expr && inProgressOnly(expr)))
          offenders.push({
            tag: head.tagName.getText(sf),
            line: sf.getLineAndCharacterOfPosition(disabled.getStart(sf)).line + 1,
          })
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return offenders
}

export const ACTION_KEYS = ['onClick', 'onSelect', 'href']

export function propertyName(
  prop: ts.ObjectLiteralElementLike,
  sf: ts.SourceFile,
): string | undefined {
  if (ts.isPropertyAssignment(prop) || ts.isShorthandPropertyAssignment(prop))
    return prop.name.getText(sf)
  if (ts.isMethodDeclaration(prop)) return prop.name.getText(sf)
  return undefined
}

export function disabledActionObjectsWithoutReason(source: string): Offender[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const offenders: Offender[] = []
  const visit = (node: ts.Node): void => {
    if (ts.isObjectLiteralExpression(node)) {
      const props = new Map(
        node.properties.flatMap((p) => {
          const name = propertyName(p, sf)
          return name ? [[name, p] as const] : []
        }),
      )
      const disabled = props.get('disabled')
      const isAction = props.has('label') && ACTION_KEYS.some((key) => props.has(key))
      const explained = props.has('disabledReason') || props.has('title')
      if (disabled && isAction && !explained) {
        const expr = ts.isPropertyAssignment(disabled)
          ? disabled.initializer
          : ts.isShorthandPropertyAssignment(disabled)
            ? disabled.name
            : undefined
        const literalFalse = expr?.kind === ts.SyntaxKind.FalseKeyword
        if (!literalFalse && !(expr && inProgressOnly(expr)))
          offenders.push({
            tag: 'action object',
            line: sf.getLineAndCharacterOfPosition(disabled.getStart(sf)).line + 1,
          })
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return offenders
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return source.includes('disabled')
    ? [...disabledWithoutReason(source), ...disabledActionObjectsWithoutReason(source)].map(
        (o) => ({ line: o.line, what: `<${o.tag}> disabled with no reason` }),
      )
    : []
}
