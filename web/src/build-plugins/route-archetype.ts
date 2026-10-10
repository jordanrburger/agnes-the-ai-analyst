import ts from 'typescript'

/** Tag of the root element each `return` of the route's `component` function yields. */
export function rootTags(source: string): string[] {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  let componentName: string | undefined
  const fns = new Map<string, ts.FunctionDeclaration>()
  const visit = (node: ts.Node): void => {
    if (ts.isFunctionDeclaration(node) && node.name) fns.set(node.name.text, node)
    if (
      ts.isPropertyAssignment(node) &&
      node.name.getText(sf) === 'component' &&
      ts.isIdentifier(node.initializer)
    )
      componentName = node.initializer.text
    ts.forEachChild(node, visit)
  }
  visit(sf)
  const fn = componentName ? fns.get(componentName) : undefined
  if (!fn?.body) return []
  const tags: string[] = []
  const collect = (node: ts.Node): void => {
    if (ts.isReturnStatement(node) && node.expression) {
      let e: ts.Expression = node.expression
      while (ts.isParenthesizedExpression(e)) e = e.expression
      if (ts.isJsxElement(e)) tags.push(e.openingElement.tagName.getText(sf))
      else if (ts.isJsxSelfClosingElement(e)) tags.push(e.tagName.getText(sf))
      else tags.push('<not jsx>')
    }
    if (!ts.isFunctionLike(node) || node === fn) ts.forEachChild(node, collect)
  }
  collect(fn)
  return tags
}

/**
 * Archetype each local name stands for: only a binding imported from `patterns` counts, under
 * whatever alias, and a name the file also declares itself is no archetype, whatever its spelling.
 */
export function archetypeBindings(source: string): Map<string, string> {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const bindings = new Map<string, string>()
  const declared = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      /(^|\/)patterns(\/index|\/FormPage|\/ProseView|\/SettingsOverview|\/SettingsArea)?$/.test(
        node.moduleSpecifier.text,
      ) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements)
        bindings.set(el.name.text, (el.propertyName ?? el.name).text)
    if (
      (ts.isFunctionDeclaration(node) ||
        ts.isClassDeclaration(node) ||
        ts.isVariableDeclaration(node)) &&
      node.name &&
      ts.isIdentifier(node.name)
    )
      declared.add(node.name.text)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  for (const name of declared) bindings.delete(name)
  return bindings
}

export function routeArchetype(source: string): string | undefined {
  const bindings = archetypeBindings(source)
  const archetypes = new Set(rootTags(source).map((tag) => bindings.get(tag)))
  if (archetypes.size !== 1) return undefined
  return [...archetypes][0]
}
