import { Button, Label, PasswordInput, TextInput } from '@keboola/design'
import { useEffect, useId, useRef, useState } from 'react'
import { ResultDialog } from './ResultDialog'
import { StateView } from './StateView'

export interface CopyShownValueProps {
  id: string
  label: string
  value: string
  secret?: boolean
  failedLabel?: string
  obtain?: never
}

export interface CopyObtainedValueProps {
  label: string
  obtain: () => Promise<string>
  pendingLabel?: string
  copiedLabel?: string
  obtainFailedText?: string
  copyFailedText?: string
  revealLabel?: string
  revealTitle?: string
  revealHint?: string
  value?: never
}

export type CopyValueProps = CopyShownValueProps | CopyObtainedValueProps

export function CopyValue(props: CopyValueProps) {
  if (props.obtain) return <CopyObtainedValue {...props} />
  return <CopyShownValue {...props} />
}

type CopyState = { kind: 'idle' } | { kind: 'copied' | 'failed'; value: string }

function CopyShownValue({
  id,
  label,
  value,
  secret = false,
  failedLabel = 'Copy failed, select the value and copy it',
}: CopyShownValueProps) {
  const [copy, setCopy] = useState<CopyState>({ kind: 'idle' })
  const attempt = useRef(0)
  const copyValue = () => {
    const run = ++attempt.current
    const settle = (kind: 'copied' | 'failed') => {
      if (run === attempt.current) setCopy({ kind, value })
    }
    if (!navigator.clipboard) {
      settle('failed')
      return
    }
    navigator.clipboard.writeText(value).then(
      () => settle('copied'),
      () => settle('failed'),
    )
  }
  const shown = copy.kind !== 'idle' && copy.value === value ? copy.kind : 'idle'
  const buttonLabel = shown === 'copied' ? 'Copied' : shown === 'failed' ? failedLabel : 'Copy'
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <div className="tw:flex tw:items-center tw:gap-2">
        {secret ? (
          <PasswordInput id={id} value={value} readOnly passwordToggleLabel={label} />
        ) : (
          <TextInput id={id} value={value} readOnly />
        )}
        <Button type="button" variant="outline" onClick={copyValue}>
          {buttonLabel}
        </Button>
      </div>
    </div>
  )
}

type ObtainState = 'idle' | 'pending' | 'copied' | 'obtain_failed' | 'copy_failed'

function writeWithinGesture(obtained: Promise<string>): Promise<void> {
  const clipboard = navigator.clipboard
  if (!clipboard) return Promise.reject(new Error('clipboard_unavailable'))
  const writeText = () => obtained.then((text) => clipboard.writeText(text))
  if (typeof ClipboardItem === 'undefined' || typeof clipboard.write !== 'function') {
    return writeText()
  }
  try {
    const blob = obtained.then((text) => new Blob([text], { type: 'text/plain' }))
    blob.catch(() => undefined)
    return clipboard.write([new ClipboardItem({ 'text/plain': blob })]).catch(writeText)
  } catch {
    return writeText()
  }
}

function writeNow(text: string): Promise<void> {
  if (!navigator.clipboard) return Promise.reject(new Error('clipboard_unavailable'))
  return navigator.clipboard.writeText(text)
}

function CopyObtainedValue({
  label,
  obtain,
  pendingLabel = 'Creating…',
  copiedLabel = 'Copied',
  obtainFailedText = 'Could not create it. Try again.',
  copyFailedText = 'Your browser blocked the clipboard. Copy again, or show it once and copy it yourself.',
  revealLabel = 'Show it once',
  revealTitle = 'Copy it now',
  revealHint = 'Select it and copy it. It will not be shown again.',
}: CopyObtainedValueProps) {
  const [state, setState] = useState<ObtainState>('idle')
  const [revealing, setRevealing] = useState<string | null>(null)
  const [revealed, setRevealed] = useState(false)
  const held = useRef<string | null>(null)
  const busy = useRef(false)
  const mounted = useRef(true)
  const fieldId = useId()

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      held.current = null
    }
  }, [])

  const settle = (next: ObtainState) => {
    busy.current = false
    if (mounted.current) setState(next)
  }

  const copyHeld = (text: string) => {
    busy.current = true
    writeNow(text).then(
      () => settle('copied'),
      () => settle('copy_failed'),
    )
  }

  const onClick = () => {
    if (busy.current) return
    if (held.current !== null) {
      copyHeld(held.current)
      return
    }
    busy.current = true
    setState('pending')
    let obtained: Promise<string>
    try {
      obtained = obtain().then((text) => {
        if (!mounted.current) throw new Error('unmounted')
        if (typeof text !== 'string' || text === '') throw new Error('empty_value')
        held.current = text
        return text
      })
    } catch (error) {
      obtained = Promise.reject(error)
    }
    const written = writeWithinGesture(obtained)
    Promise.allSettled([obtained, written]).then(([got, wrote]) => {
      if (got.status === 'rejected') settle('obtain_failed')
      else settle(wrote.status === 'fulfilled' ? 'copied' : 'copy_failed')
    })
  }

  const openReveal = () => {
    if (held.current !== null) setRevealing(held.current)
  }

  const closeReveal = () => {
    setRevealing(null)
    setRevealed(true)
  }

  const pending = state === 'pending'
  const buttonLabel = pending ? pendingLabel : state === 'copied' ? copiedLabel : label
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div>
        <Button
          type="button"
          variant="primary"
          isLoading={pending}
          disabled={pending}
          aria-busy={pending}
          onClick={onClick}
        >
          {buttonLabel}
        </Button>
      </div>
      <div aria-live="polite">
        {pending && <span className="tw:sr-only">{pendingLabel}</span>}
        {state === 'copied' && <span className="tw:sr-only">{copiedLabel}</span>}
        {state === 'obtain_failed' && <StateView state="failed" message={obtainFailedText} />}
        {state === 'copy_failed' && (
          <StateView
            state="blocked"
            message={copyFailedText}
            action={
              !revealed && (
                <Button type="button" variant="outline" onClick={openReveal}>
                  {revealLabel}
                </Button>
              )
            }
          />
        )}
      </div>
      {revealing !== null && (
        <ResultDialog title={revealTitle} onClose={closeReveal}>
          <p className="tw:m-0">{revealHint}</p>
          <TextInput
            id={fieldId}
            aria-label={label}
            value={revealing}
            readOnly
            autoComplete="off"
            spellCheck={false}
            onFocus={(event) => event.currentTarget.select()}
          />
        </ResultDialog>
      )}
    </div>
  )
}
