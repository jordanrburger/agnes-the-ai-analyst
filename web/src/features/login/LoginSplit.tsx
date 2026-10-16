import { AuthLayout, Card, Separator } from '@keboola/design'
import type { ReactNode } from 'react'
import { KeboolaWordmark } from './KeboolaWordmark'

/**
 * The sign-in frame: product pitch on the start side, the sign-in card beside it.
 *
 * - The pitch panel hides below `lg`, so a phone shows only the card.
 */
export function LoginSplit({ features, children }: { features: ReactNode; children: ReactNode }) {
  return (
    <AuthLayout
      asideSide="start"
      aside={
        <div className="tw:flex tw:flex-1 tw:items-center tw:justify-center tw:bg-primary tw:px-8 tw:py-6 tw:text-white">
          <div className="tw:max-w-[480px]">{features}</div>
        </div>
      }
    >
      <AuthLayout.Content>
        <LoginCard>{children}</LoginCard>
      </AuthLayout.Content>
    </AuthLayout>
  )
}

export function MadeBy() {
  return (
    <div className="tw:mt-5 tw:flex tw:items-center tw:gap-2 tw:text-sm">
      <span>Made by</span>
      <KeboolaWordmark />
    </div>
  )
}

export function LoginCard({ children }: { children: ReactNode }) {
  return (
    <Card>
      <Card.Content className="tw:flex tw:flex-col tw:gap-4 tw:px-12 tw:py-12 tw:text-center">
        {children}
      </Card.Content>
    </Card>
  )
}

export function LoginHeading({ title, description }: { title: string; description: ReactNode }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <h2 className="tw:text-xl tw:font-semibold">{title}</h2>
      <p className="tw:text-muted-foreground">{description}</p>
    </div>
  )
}

export function FeaturesTitle({ children }: { children: ReactNode }) {
  return (
    <h1 className="tw:mb-3 tw:text-inherit tw:text-3xl tw:leading-tight tw:font-semibold">
      {children}
    </h1>
  )
}

export function FeaturesSubtitle({ children }: { children: ReactNode }) {
  return (
    <p className="tw:mb-6 tw:leading-relaxed" style={{ opacity: 0.9 }}>
      {children}
    </p>
  )
}

export function Divider() {
  return <Separator label="or" className="tw:my-4 tw:w-full" />
}

export function LoginLogo({ svg }: { svg: string }) {
  if (!svg) return null
  return (
    <img
      className="tw:max-h-12 tw:self-center"
      style={{ maxWidth: 200 }}
      src={`data:image/svg+xml;utf8,${encodeURIComponent(svg)}`}
      alt=""
    />
  )
}
