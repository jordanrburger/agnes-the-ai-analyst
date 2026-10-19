import { Button, Kbd, ToggleGroup } from '@keboola/design'
import { CodeBlock, CopyValue, Note } from '../../patterns'
import { createContext, useContext, useState, type ReactNode } from 'react'

export type Os = 'unix' | 'windows'

const OsContext = createContext<{ os: Os; setOs: (os: Os) => void }>({
  os: 'unix',
  setOs: () => undefined,
})

export function OsProvider({ children }: { children: ReactNode }) {
  const [os, setOs] = useState<Os>('unix')
  return <OsContext.Provider value={{ os, setOs }}>{children}</OsContext.Provider>
}

export function useOs() {
  return useContext(OsContext)
}

export function OsTabs() {
  const { os, setOs } = useOs()
  return (
    <ToggleGroup
      type="single"
      size="small"
      aria-label="Operating system"
      value={os}
      onValueChange={(value: string) => value && setOs(value as Os)}
    >
      <ToggleGroup.Item value="unix">macOS / Linux</ToggleGroup.Item>
      <ToggleGroup.Item value="windows">Windows (PowerShell)</ToggleGroup.Item>
    </ToggleGroup>
  )
}

export function OsCommand({ unix, windows }: { unix: string; windows: string }) {
  const { os } = useOs()
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <OsTabs />
      <CopyValue label="Command" value={os === 'unix' ? unix : windows} />
    </div>
  )
}

export function StepMarker({ number }: { number: number }) {
  return (
    <div
      aria-hidden="true"
      className="tw:flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-full tw:bg-primary tw:text-sm tw:font-semibold tw:text-primary-foreground"
    >
      {number}
    </div>
  )
}

export function SectionHead({
  eyebrow,
  title,
  lede,
  id,
}: {
  eyebrow?: string
  title: ReactNode
  lede?: ReactNode
  id?: string
}) {
  return (
    <header className="tw:flex tw:flex-col tw:gap-2" id={id}>
      {eyebrow ? <Eyebrow>{eyebrow}</Eyebrow> : null}
      <h2 className="tw:m-0 tw:text-2xl tw:font-semibold tw:text-foreground">{title}</h2>
      {lede ? <p className="tw:m-0 tw:max-w-prose tw:text-muted-foreground">{lede}</p> : null}
    </header>
  )
}

export function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <div className="tw:text-xs tw:font-semibold tw:tracking-wide tw:text-muted-foreground tw:uppercase">
      {children}
    </div>
  )
}

export function Callout({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <Note tone="neutral" heading={title}>
      {children}
    </Note>
  )
}

export function Code({ children }: { children: ReactNode }) {
  return <code className="tw:font-mono tw:text-foreground">{children}</code>
}

export function Keys({ keys }: { keys: string[] }) {
  return (
    <>
      {keys.map((key, index) => (
        <span key={key}>
          {index > 0 ? '+' : null}
          <Kbd>{key}</Kbd>
        </span>
      ))}
    </>
  )
}

export function Terminal({ title, text }: { title: string; text: string }) {
  return <CodeBlock label={title} code={text} />
}

export function ScrollToButton({
  target,
  variant,
  children,
}: {
  target: string
  variant: 'primary' | 'secondary'
  children: ReactNode
}) {
  return (
    <Button
      type="button"
      variant={variant}
      onClick={() => document.getElementById(target)?.scrollIntoView({ behavior: 'smooth' })}
    >
      {children}
    </Button>
  )
}
