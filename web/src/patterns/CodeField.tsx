import { ButtonInline } from '@keboola/design'
import { CatchBoundary } from '@tanstack/react-router'
import type { LANGUAGE_MODE } from '@keboola/design/editors'
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'
import { StateView } from './StateView'

const CodeEditorField = lazy(() =>
  import('@keboola/design/editors').then((module) => ({ default: module.CodeEditorField })),
)

const editorResetKey = () => 'code-editor'
const EditorLoadFailed = () => (
  <StateView state="failed" message="The editor could not load." size="inline" />
)

export interface CodeTool {
  label: string
  run: (value: string) => Promise<string | void>
}

export interface CodeFieldProps {
  label: string
  value: string
  help?: ReactNode
  required?: boolean
  placeholder?: string
  mode?: LANGUAGE_MODE
  inputLocked?: boolean
  compareTo?: string
  compareLabel?: string
  tools?: CodeTool[]
  onValue?: (value: string) => void
}

function ToolButton({
  tool,
  value,
  onValue,
}: {
  tool: CodeTool
  value: string
  onValue?: (value: string) => void
}) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      const next = await tool.run(value)
      if (typeof next === 'string' && next !== value) onValue?.(next)
    } finally {
      setBusy(false)
    }
  }
  return (
    <ButtonInline type="button" disabled={busy} onClick={() => void run()}>
      {tool.label}
    </ButtonInline>
  )
}

export default function CodeField({
  label,
  value,
  help,
  required,
  placeholder,
  mode = 'text/plain',
  inputLocked,
  compareTo,
  compareLabel = 'Show changes',
  tools = [],
  onValue,
}: CodeFieldProps) {
  const [comparing, setComparing] = useState(false)
  const canCompare = compareTo !== undefined && compareTo !== value
  const showDiff = comparing && canCompare
  const hasTools = canCompare || tools.length > 0
  const rootRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const markEditable = () => {
      for (const content of root.querySelectorAll('.cm-content:not([tabindex])')) {
        content.setAttribute('tabindex', '0')
      }
    }
    markEditable()
    const observer = new MutationObserver(markEditable)
    observer.observe(root, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [])
  return (
    <div ref={rootRef} className="code-field">
      <CatchBoundary getResetKey={editorResetKey} errorComponent={EditorLoadFailed}>
        <Suspense fallback={<StateView state="loading" message="Loading editor…" size="inline" />}>
          <CodeEditorField
            label={label}
            help={help}
            required={required}
            placeholder={placeholder}
            mode={mode}
            inputLocked={inputLocked}
            editorClassName="code-field__editor"
            withLineNumbers
            withLineWrapping
            previousValue={showDiff ? compareTo : undefined}
            withCollapseUnchanged={showDiff}
            action={
              hasTools && (
                <span className="form-page__field-tools">
                  {canCompare && (
                    <ButtonInline
                      type="button"
                      aria-pressed={showDiff}
                      onClick={() => setComparing((on) => !on)}
                    >
                      {showDiff ? 'Hide changes' : compareLabel}
                    </ButtonInline>
                  )}
                  {tools.map((tool) => (
                    <ToolButton key={tool.label} tool={tool} value={value} onValue={onValue} />
                  ))}
                </span>
              )
            }
          />
        </Suspense>
      </CatchBoundary>
    </div>
  )
}
