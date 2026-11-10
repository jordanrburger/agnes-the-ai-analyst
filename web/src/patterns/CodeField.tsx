import { ButtonInline } from '@keboola/design'
import { CodeEditorField, type LANGUAGE_MODE } from '@keboola/design/editors'
import { useEffect, useRef, useState, type ReactNode } from 'react'

export interface CodeTool {
  label: string
  run: (value: string) => Promise<void>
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
}

function ToolButton({ tool, value }: { tool: CodeTool; value: string }) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      await tool.run(value)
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
                <ToolButton key={tool.label} tool={tool} value={value} />
              ))}
            </span>
          )
        }
      />
    </div>
  )
}
