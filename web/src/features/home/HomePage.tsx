import { Button, Collapsible } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import { LoadFailed, Note, PageSkeleton } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { AgentSetup } from './AgentSetup'
import { ConnectSection } from './ConnectSection'
import type { HomeApi, HomePage as HomeData } from './api'
import { Explore, WhatsNew } from './Explore'
import { FirstSession } from './FirstSession'
import { Hero, type SupportPart } from './Hero'
import { OsProvider, SectionHead } from './parts'
import { StatusFrame } from './StatusFrame'
import { Surfaces } from './Surfaces'
import { loadFailureReason } from '../../api/errorMessages'

export interface HomePageProps {
  client: HomeApi
  userName: string | null
  userEmail: string | null
  brand: string
  brandShort: string
  support: SupportPart[]
  installed: boolean
  tool: string | null
  searching: boolean
  connectPage: boolean
}

export function HomePage(props: HomePageProps) {
  const page = useQuery({ queryKey: ['home', 'page'], queryFn: () => props.client.page() })
  if (page.isPending) return <PageSkeleton kind="detail" label="Loading your home page…" />
  if (page.isError) return <LoadFailed what="your home page" query={page} size="page" />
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
  tool,
  searching,
  connectPage,
}: HomePageProps & { data: HomeData }) {
  const hash = useRouterState({ select: (state) => state.location.hash })
  const deepLinked = hash === 'connect' || hash === 'cli' || tool !== null || searching
  const reload = () => window.location.reload()
  const markOnboarded = async () => {
    await client.setOnboarded(true, 'self_acknowledged')
    reload()
  }

  const connect = connectPage ? (
    <ConnectPointer brand={brand} />
  ) : (
    <ConnectSection
      client={client}
      data={data}
      brand={brand}
      brandShort={brandShort}
      initialTool={tool}
      deepLinked={deepLinked}
      onMarkOnboarded={markOnboarded}
    />
  )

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
            <AnotherMachine open={installed || deepLinked}>
              <div className="tw:flex tw:flex-col tw:gap-12">
                <AgentSetup
                  client={client}
                  brand={brand}
                  agents={data.agents}
                  connectorUi={data.mcp_connector_ui}
                  workspaceDir={data.workspace_dir}
                  onboarded
                  examplePrompts={data.example_prompts}
                />
                {connect}
              </div>
            </AnotherMachine>
          </>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-6">
            <AgentSetup
              client={client}
              brand={brand}
              agents={data.agents}
              connectorUi={data.mcp_connector_ui}
              workspaceDir={data.workspace_dir}
              onboarded={false}
              examplePrompts={data.example_prompts}
            />
            {connect}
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

function ConnectPointer({ brand }: { brand: string }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-4">
      <SectionHead
        eyebrow="Set up"
        title={`Use ${brand} in your AI tool`}
        lede="Connect Claude or the tool you already use, or set up the terminal."
      />
      <div>
        <Button asChild variant="secondary">
          <AppLink href="/connect">Open setup</AppLink>
        </Button>
      </div>
    </section>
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
      setError(`Couldn't reset your setup. ${loadFailureReason(err)}`)
      setBusy(false)
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Note
        tone="neutral"
        action={{ label: busy ? 'Resetting…' : 'Mark me as offboarded', onClick: offboard }}
      >
        Setting up another machine? <AppLink href="/home#cli">The install guide</AppLink> has the
        login step. Wiped this workspace and need the full setup view back?
      </Note>
      {error ? (
        <Note
          tone="neutral"
          icon="danger"
          role="alert"
          action={{ label: 'Try again', onClick: offboard }}
        >
          {error}
        </Note>
      ) : null}
    </div>
  )
}

function AnotherMachine({ open, children }: { open: boolean; children: React.ReactNode }) {
  const [isOpen, setIsOpen] = useState(open)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    setIsOpen(true)
    ref.current?.scrollIntoView({ behavior: 'smooth' })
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
