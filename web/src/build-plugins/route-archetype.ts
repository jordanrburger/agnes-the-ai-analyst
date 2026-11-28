import ts from 'typescript'
import { SHARED_LISTS } from './shared-lists'

interface RootElement {
  tag: string
  attributes: string[]
}

const NOT_JSX: RootElement = { tag: '<not jsx>', attributes: [] }

function attributeNames(attributes: ts.JsxAttributes, sf: ts.SourceFile): string[] {
  return attributes.properties.flatMap((attribute) =>
    ts.isJsxAttribute(attribute) ? [attribute.name.getText(sf)] : [],
  )
}

function rootElements(source: string): RootElement[] {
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
  const elements: RootElement[] = []
  const collect = (node: ts.Node): void => {
    if (ts.isReturnStatement(node) && node.expression) {
      let e: ts.Expression = node.expression
      while (ts.isParenthesizedExpression(e)) e = e.expression
      const opening = ts.isJsxElement(e) ? e.openingElement : e
      if (ts.isJsxOpeningElement(opening) || ts.isJsxSelfClosingElement(opening))
        elements.push({
          tag: opening.tagName.getText(sf),
          attributes: attributeNames(opening.attributes, sf),
        })
      else elements.push(NOT_JSX)
    }
    if (!ts.isFunctionLike(node) || node === fn) ts.forEachChild(node, collect)
  }
  collect(fn)
  return elements
}

export function rootTags(source: string): string[] {
  return rootElements(source).map((element) => element.tag)
}

export function rootAttributes(source: string): Set<string> {
  return new Set(rootElements(source).flatMap((element) => element.attributes))
}

export function usedNames(source: string): Set<string> {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const names = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node))
      names.add(node.tagName.getText(sf))
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression))
      names.add(node.expression.text)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return names
}

export function importedNames(source: string): Map<string, string> {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const imports = new Map<string, string>()
  for (const node of sf.statements)
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements)
        imports.set((el.propertyName ?? el.name).text, node.moduleSpecifier.text)
  return imports
}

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
      /(^|\/)patterns(\/index|\/FormPage|\/ProseView|\/SettingsOverview|\/SettingsArea|\/BuilderShell|\/LandingPage|\/SignInPage)?$/.test(
        node.moduleSpecifier.text,
      ) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements)
        bindings.set(el.name.text, (el.propertyName ?? el.name).text)
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    ) {
      const specifier = node.moduleSpecifier.text
      for (const el of node.importClause.namedBindings.elements) {
        const shared = SHARED_LISTS.find(
          (list) =>
            list.kind === 'component' &&
            list.export === (el.propertyName ?? el.name).text &&
            specifier.endsWith(`/${list.module}`),
        )
        if (shared) bindings.set(el.name.text, 'IndexPage')
      }
    }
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
