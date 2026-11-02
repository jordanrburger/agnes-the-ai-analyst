import { ButtonInline } from '@keboola/design'
import { CodeEditorField, type LANGUAGE_MODE } from '@keboola/design/editors'
import { useState, type ReactNode } from 'react'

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
  return (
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
  )
}
