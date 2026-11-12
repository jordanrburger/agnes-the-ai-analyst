import { Button, Kbd } from '@keboola/design'
import { CopyValue, Note } from '../../patterns'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { Segmented } from '../../patterns/Segmented'

export type Os = 'unix' | 'windows'

const OsContext = createContext<{ os: Os; setOs: (os: Os) => void }>({
  os: 'unix',
  setOs: () => undefined,
})

function detectOs(): Os {
  return /^win/i.test(navigator.platform) || /windows/i.test(navigator.userAgent)
    ? 'windows'
    : 'unix'
}

export function OsProvider({ children }: { children: ReactNode }) {
  const [os, setOs] = useState<Os>(detectOs)
  return <OsContext.Provider value={{ os, setOs }}>{children}</OsContext.Provider>
}

export function useOs() {
  return useContext(OsContext)
}

export function OsTabs() {
  const { os, setOs } = useOs()
  return (
    <Segmented
      type="single"
      size="small"
      aria-label="Operating system"
      value={os}
      onValueChange={(value: string) => value && setOs(value as Os)}
    >
      <Segmented.Item value="unix">macOS / Linux</Segmented.Item>
      <Segmented.Item value="windows">Windows (PowerShell)</Segmented.Item>
    </Segmented>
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
  return (
    <figure
      aria-label={title}
      className="tw:m-0 tw:overflow-hidden tw:rounded-lg tw:bg-neutral-800 tw:text-white"
    >
      <div className="tw:flex tw:items-center tw:gap-2 tw:px-4 tw:py-3" aria-hidden="true">
        <span className="tw:size-3 tw:rounded-full tw:bg-error-500" />
        <span className="tw:size-3 tw:rounded-full tw:bg-warning-500" />
        <span className="tw:size-3 tw:rounded-full tw:bg-green-500" />
        <span className="tw:ml-2 tw:font-mono tw:text-xs">{title}</span>
      </div>
      <div className="tw:overflow-x-auto tw:px-4 tw:pb-4 tw:font-mono tw:text-[13px] tw:leading-relaxed tw:whitespace-pre-wrap">
        {text}
      </div>
    </figure>
  )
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
