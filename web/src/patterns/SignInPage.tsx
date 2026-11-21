import { Alert, Button, Separator } from '@keboola/design'
import { useEffect, useRef, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { Iridescence } from './motion'
import { SkeletonBlock } from './PageSkeleton'
import './SignInPage.css'

export interface SignInPageProps {
  title: ReactNode
  description?: ReactNode
  note?: ReactNode
  logoSvg?: string
  error?: ReactNode
  footnote?: ReactNode
  loading?: boolean
  view?: string
  children?: ReactNode
}

export function SignInPage({
  title,
  description,
  note,
  logoSvg,
  error,
  footnote,
  loading,
  view,
  children,
}: SignInPageProps) {
  const titleRef = useRef<HTMLHeadingElement | null>(null)
  const shownView = useRef(view)
  useEffect(() => {
    if (view === shownView.current) return
    shownView.current = view
    const active = document.activeElement
    if (active && active !== document.body) return
    titleRef.current?.focus()
  }, [view])
  return (
    <div className="sign-in-page">
      <div className="sign-in-page__backdrop" aria-hidden="true">
        <Iridescence fade="none" strength={0.82} detail={3.4} warp={1.3} sheen={0.2} follow={1.4} />
        <div className="sign-in-page__veil" />
      </div>
      <div className="sign-in-page__panel tailwindcss-preflight">
        {loading ? (
          <SkeletonBlock label="Loading sign-in options" lines={4} />
        ) : (
          <>
            <div className="sign-in-page__head">
              {logoSvg ? (
                <img
                  className="sign-in-page__logo"
                  src={`data:image/svg+xml;utf8,${encodeURIComponent(logoSvg)}`}
                  alt=""
                />
              ) : (
                <img
                  className="sign-in-page__orb"
                  src="/static/img/agnes-orb.png"
                  width={44}
                  height={44}
                  alt=""
                />
              )}
              <h1
                ref={titleRef}
                className="sign-in-page__title"
                tabIndex={view === undefined ? undefined : -1}
              >
                {title}
              </h1>
              {description ? <p className="sign-in-page__lead">{description}</p> : null}
              {note ? <p className="sign-in-page__note">{note}</p> : null}
            </div>
            {error ? (
              <Alert variant="error" role="alert">
                {error}
              </Alert>
            ) : null}
            {children}
            {footnote ? <p className="sign-in-page__footnote">{footnote}</p> : null}
          </>
        )}
      </div>
    </div>
  )
}

export function SignInNote({ children }: { children: ReactNode }) {
  return <p className="sign-in-page__text">{children}</p>
}

export function SignInDivider() {
  return <Separator label="or" />
}

export function SignInBackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Button asChild block size="large" variant="invisible">
      <AppLink href={href}>{children}</AppLink>
    </Button>
  )
}
