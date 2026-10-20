import { Button, Collapsible } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { errorDetail } from '../../api/errors'
import { Note, PageSkeleton, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { AgentSetup } from './AgentSetup'
import type { HomeApi, HomePage as HomeData } from './api'
import { Explore, WhatsNew } from './Explore'
import { FirstSession } from './FirstSession'
import { Hero, type SupportPart } from './Hero'
import { ManualSetup } from './ManualSetup'
import { OsProvider } from './parts'
import { StatusFrame } from './StatusFrame'
import { Surfaces } from './Surfaces'

export interface HomePageProps {
  client: HomeApi
  userName: string | null
  userEmail: string | null
  brand: string
  brandShort: string
  support: SupportPart[]
  installed: boolean
}

export function HomePage(props: HomePageProps) {
  const page = useQuery({ queryKey: ['home', 'page'], queryFn: () => props.client.page() })
  if (page.isPending) return <PageSkeleton kind="detail" label="Loading your home page…" />
  if (page.isError)
    return <StateView state="failed" message="Couldn't load your home page. Reload to try again." />
  return <HomeView {...props} data={page.data} />
}

function displayName(name: string | null, email: string | null) {
  if (name && name !== email) return name
  return (email ?? '').split('@')[0] || 'there'
}

function HomeView({
  client,
  data,
  userName,
  userEmail,
  brand,
  brandShort,
  support,
  installed,
}: HomePageProps & { data: HomeData }) {
  const reload = () => window.location.reload()
  const markOnboarded = async () => {
    await client.setOnboarded(true, 'self_acknowledged')
    reload()
  }

  return (
    <OsProvider>
      <div className="tw:flex tw:w-full tw:flex-col tw:gap-12 tw:pb-8">
        <Hero
          name={displayName(userName, userEmail)}
          brand={brand}
          brandShort={brandShort}
          onboarded={data.onboarded}
          overviewHtml={data.overview_html}
          support={support}
        />
        {data.onboarded && data.status_frame ? <StatusFrame client={client} /> : null}
        {data.onboarded ? (
          <>
            <OffboardStrip client={client} onDone={reload} />
            <AnotherMachine open={installed}>
              <AgentSetup
                client={client}
                brand={brand}
                agents={data.agents}
                workspaceDir={data.workspace_dir}
                onboarded
                examplePrompts={data.example_prompts}
              />
            </AnotherMachine>
          </>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-6">
            <AgentSetup
              client={client}
              brand={brand}
              agents={data.agents}
              workspaceDir={data.workspace_dir}
              onboarded={false}
              examplePrompts={data.example_prompts}
            />
            <ManualSetup
              client={client}
              brandShort={brandShort}
              workspaceDir={data.workspace_dir}
              automode={data.automode}
              setupScript={data.setup_script}
              onMarkOnboarded={markOnboarded}
            />
          </div>
        )}
        <FirstSession
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          launcher={data.workspace_launcher_word}
        />
        <Surfaces
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          launcher={data.workspace_launcher_word}
        />
        <Explore brandShort={brandShort} isAdmin={data.is_admin} />
        {data.news_intro_html ? <WhatsNew html={data.news_intro_html} /> : null}
      </div>
    </OsProvider>
  )
}

function OffboardStrip({ client, onDone }: { client: HomeApi; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const offboard = async () => {
    setBusy(true)
    setError(null)
    try {
      await client.setOnboarded(false, 'self_unmark')
      onDone()
    } catch (err) {
      setError(`Couldn't reset your setup: ${errorDetail(err)}. Try again.`)
      setBusy(false)
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Note
        tone="neutral"
        action={{ label: busy ? 'Resetting…' : 'Mark me as offboarded', onClick: offboard }}
      >
        Setting up another machine? <AppLink href="/how-it-works#cli">The install guide</AppLink>{' '}
        has the login step. Wiped this workspace and need the full setup view back?
      </Note>
      {error ? <StateView state="failed" message={error} /> : null}
    </div>
  )
}

function AnotherMachine({ open, children }: { open: boolean; children: React.ReactNode }) {
  const [isOpen, setIsOpen] = useState(open)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ behavior: 'smooth' })
  }, [open])
  return (
    <div ref={ref}>
      <Collapsible open={isOpen} onOpenChange={setIsOpen}>
        <Collapsible.Trigger asChild>
          <Button type="button" variant="secondary">
            Set up another machine or agent
          </Button>
        </Collapsible.Trigger>
        <Collapsible.Content>
          <div className="tw:mt-5">{children}</div>
        </Collapsible.Content>
      </Collapsible>
    </div>
  )
}
