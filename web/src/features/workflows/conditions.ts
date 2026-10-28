import { humanize } from './present'

export interface ConditionText {
  text: string
  exact: string
}

export const CONDITION_FALLBACK = 'The condition is met'

type Literal = string | number | boolean | null

type Node =
  | { kind: 'ref'; root: string; path: string[] }
  | { kind: 'lit'; value: Literal }
  | { kind: 'not'; operand: Node }
  | { kind: 'compare'; op: string; left: Node; right: Node }
  | { kind: 'logic'; op: 'and' | 'or'; left: Node; right: Node }

type Token =
  | { kind: 'ref'; root: string; path: string[] }
  | { kind: 'lit'; value: Literal }
  | { kind: 'op'; op: string }

const TOKEN =
  /\s*(?:(\$[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_-]+|\[\d+\])*)|(-?\d+(?:\.\d+)?)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(==|!=|<=|>=|&&|\|\||<|>|!|\(|\))|([A-Za-z_][A-Za-z0-9_]*))/y

const WORD_OPERATORS: Record<string, string> = { and: '&&', or: '||', not: '!' }
const LITERAL_WORDS: Record<string, Literal> = { true: true, false: false, null: null }

function tokenize(source: string): Token[] | null {
  const text = source.trimEnd()
  const out: Token[] = []
  TOKEN.lastIndex = 0
  while (TOKEN.lastIndex < text.length) {
    const start = TOKEN.lastIndex
    const match = TOKEN.exec(text)
    if (!match || TOKEN.lastIndex === start) return null
    const [, ref, num, str, op, word] = match
    if (ref) {
      const parts = ref
        .slice(1)
        .split(/\.|\[|\]/)
        .filter(Boolean)
      out.push({ kind: 'ref', root: parts[0] ?? '', path: parts.slice(1) })
    } else if (num) out.push({ kind: 'lit', value: Number(num) })
    else if (str) out.push({ kind: 'lit', value: str.slice(1, -1) })
    else if (op) out.push({ kind: 'op', op })
    else if (word && word in WORD_OPERATORS)
      out.push({ kind: 'op', op: WORD_OPERATORS[word] as string })
    else if (word && word in LITERAL_WORDS)
      out.push({ kind: 'lit', value: LITERAL_WORDS[word] as Literal })
    else return null
  }
  return out
}

function parse(tokens: Token[]): Node | null {
  let at = 0
  const isOp = (...ops: string[]) => {
    const t = tokens[at]
    return t?.kind === 'op' && ops.includes(t.op)
  }
  const disjunction = (): Node | null => {
    let left = conjunction()
    while (left && isOp('||')) {
      at++
      const right = conjunction()
      if (!right) return null
      left = { kind: 'logic', op: 'or', left, right }
    }
    return left
  }
  const conjunction = (): Node | null => {
    let left = negation()
    while (left && isOp('&&')) {
      at++
      const right = negation()
      if (!right) return null
      left = { kind: 'logic', op: 'and', left, right }
    }
    return left
  }
  const negation = (): Node | null => {
    if (isOp('!')) {
      at++
      const operand = negation()
      return operand ? { kind: 'not', operand } : null
    }
    return comparison()
  }
  const comparison = (): Node | null => {
    const left = operand()
    if (!left || !isOp('==', '!=', '<', '<=', '>', '>=')) return left
    const op = (tokens[at++] as { op: string }).op
    const right = operand()
    return right ? { kind: 'compare', op, left, right } : null
  }
  const operand = (): Node | null => {
    const t = tokens[at++]
    if (!t) return null
    if (t.kind === 'ref') return t
    if (t.kind === 'lit') return t
    if (t.op === '(') {
      const inner = disjunction()
      if (!inner || !isOp(')')) return null
      at++
      return inner
    }
    return null
  }
  const tree = disjunction()
  return tree && at === tokens.length ? tree : null
}

interface Ref {
  root: string
  path: string[]
}

let scope: ReadonlySet<string> = new Set()

function source(ref: Ref): string {
  if (ref.root === 'bindings' || ref.root === 'run') return 'Input'
  if (scope.has(ref.root)) return `Current ${humanize(ref.root).toLowerCase()}`
  return humanize(ref.root)
}

function name(ref: Ref): string {
  const raw =
    ref.root === 'bindings'
      ? ref.path.slice(0, 1)
      : ref.path[0] === 'output'
        ? ref.path.slice(1)
        : ref.path
  const text = raw.map((p) => humanize(p).toLowerCase()).join(' ')
  return text || 'result'
}

function value(literal: Literal): string {
  if (literal === true) return 'yes'
  if (literal === false) return 'no'
  if (literal === null) return 'empty'
  return String(literal)
}

const WORDS: Record<string, string> = {
  '==': 'is',
  '!=': 'is not',
  '<': 'is less than',
  '<=': 'is at most',
  '>': 'is more than',
  '>=': 'is at least',
}

function about(ref: Ref, phrase: string): string {
  return `${source(ref)}: ${phrase}`
}

function operandText(node: Node): string {
  if (node.kind === 'ref') return `${source(node)} ${name(node)}`
  if (node.kind === 'lit') return value(node.value)
  return render(node, true)
}

function present(ref: Ref, yes: boolean): string {
  return about(ref, yes ? name(ref) : `no ${name(ref)}`)
}

function compare(node: Extract<Node, { kind: 'compare' }>): string {
  const { left, right, op } = node
  if (left.kind === 'ref' && right.kind === 'lit') {
    const same = op === '=='
    if (typeof right.value === 'boolean' && (op === '==' || op === '!='))
      return present(left, same === right.value)
    if (right.value === null && (op === '==' || op === '!=')) {
      return about(left, same ? `no ${name(left)}` : `has ${name(left)}`)
    }
    return about(left, `${name(left)} ${WORDS[op]} ${value(right.value)}`)
  }
  return `${operandText(left)} ${WORDS[op]} ${operandText(right)}`
}

function render(node: Node, nested: boolean): string {
  switch (node.kind) {
    case 'ref':
      return present(node, true)
    case 'lit':
      return value(node.value)
    case 'not':
      return node.operand.kind === 'ref'
        ? present(node.operand, false)
        : `not (${render(node.operand, false)})`
    case 'compare':
      return compare(node)
    case 'logic': {
      const joined = `${render(node.left, true)} ${node.op} ${render(node.right, true)}`
      return nested ? `(${joined})` : joined
    }
  }
}

export function describeCondition(
  expression: string,
  loops: ReadonlySet<string> = new Set(),
): ConditionText {
  const tokens = tokenize(expression)
  const tree = tokens && tokens.length > 0 ? parse(tokens) : null
  scope = loops
  try {
    return { text: tree ? render(tree, false) : CONDITION_FALLBACK, exact: expression }
  } finally {
    scope = new Set()
  }
}
