import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { ComputedNode, FormField, FormValues } from '../../../patterns/FormPage'
import { humanize } from '../present'

const REFERENCE = /\$([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_]+|\[\d+\])*)/g
const BINDING_NAME = /^\.([A-Za-z0-9_]+)/

export function usesIn(text: string, titles: ReadonlyMap<string, string>): string[] {
  const out: string[] = []
  for (const match of text.matchAll(REFERENCE)) {
    const root = match[1] ?? ''
    let label: string | undefined
    if (root === 'bindings') {
      const name = BINDING_NAME.exec(match[2] ?? '')?.[1]
      label = name ? humanize(name) : undefined
    } else if (titles.has(root)) label = `Result of ${titles.get(root)}`
    if (label && !out.includes(label)) out.push(label)
  }
  return out
}

function describedControl(box: HTMLElement): Element | undefined {
  if (!box.id) return undefined
  const scope = box.closest('form') ?? box.ownerDocument
  return [...scope.querySelectorAll('[aria-describedby]')].find((element) =>
    (element.getAttribute('aria-describedby') ?? '').split(/\s+/).includes(box.id),
  )
}

function fieldOf(box: HTMLElement): HTMLElement | null {
  const control = describedControl(box)
  for (let node = box.parentElement; node && node.tagName !== 'FORM'; node = node.parentElement) {
    if (
      control
        ? node.contains(control)
        : node.matches('label, [role="group"]') || node.querySelector('label')
    )
      return node
  }
  return null
}

function FieldHelp({ text, uses }: { text: ReactNode; uses: readonly string[] }) {
  const mark = useRef<HTMLSpanElement>(null)
  const [focused, setFocused] = useState(false)
  const showsText = Boolean(text) && focused
  const showsUses = uses.length > 0
  useEffect(() => {
    const box = mark.current?.parentElement
    const field = box ? fieldOf(box) : null
    if (!field) {
      setFocused(true)
      return
    }
    const within = (target: EventTarget | null) => target instanceof Node && field.contains(target)
    setFocused(within(field.ownerDocument.activeElement))
    const enter = () => setFocused(true)
    const leave = (event: FocusEvent) => setFocused(within(event.relatedTarget))
    field.addEventListener('focusin', enter)
    field.addEventListener('focusout', leave)
    return () => {
      field.removeEventListener('focusin', enter)
      field.removeEventListener('focusout', leave)
    }
  }, [])
  useEffect(() => {
    const box = mark.current?.parentElement
    if (box) box.hidden = !showsText && !showsUses
  }, [showsText, showsUses])
  return (
    <span ref={mark}>
      {text ? (
        <span hidden={!focused} className="tw:block">
          {text}
        </span>
      ) : null}
      {showsUses ? <span className="tw:block">Uses: {uses.join(', ')}</span> : null}
    </span>
  )
}

function resolved(node: ComputedNode | undefined, values: FormValues): ReactNode {
  return typeof node === 'function' ? node(values) : node
}

export function quietHelp(
  fields: readonly FormField[],
  titles: ReadonlyMap<string, string>,
): FormField[] {
  return fields.map((field) => {
    const original = field.help
    const readsValues = field.kind === 'text' || field.kind === 'multiline'
    if (original === undefined && !readsValues) return field
    if (typeof original !== 'function' && !readsValues)
      return { ...field, help: <FieldHelp text={original} uses={[]} /> }
    const help = (values: FormValues): ReactNode => {
      const text = resolved(original, values)
      const raw = readsValues ? values[field.name] : undefined
      const uses = typeof raw === 'string' ? usesIn(raw, titles) : []
      return text || uses.length > 0 ? <FieldHelp text={text} uses={uses} /> : undefined
    }
    return { ...field, help }
  })
}
