import { Button, ButtonInline, Collapsible } from '@keboola/design'
import { useEffect } from 'react'
import {
  AppLink,
  chatHref,
  FactList,
  SidePanelSection,
  SignInStatus,
  type Fact,
} from '../../patterns'
import type { ConnectionSource, MyConnectionsApi } from './api'
import { ConnectionSignIn } from './ConnectionCard'
import { accessText, describedMember, sourceName, sourceSignIn, type ToolItem } from './model'
import { SourceCredentialSignIn } from './SourceCredentialCard'

export interface ToolPanelProps {
  item: ToolItem
  brand: string
  isAdmin: boolean
  client: MyConnectionsApi
  onChanged: () => Promise<unknown>
  focusSource?: string
}

type SignInProps = Omit<ToolPanelProps, 'item' | 'focusSource'> & { source: ConnectionSource }

export function chatQuestion(item: ToolItem, canChat: boolean): string | null {
  if (!canChat || item.signIn !== 'connected' || item.reason) return null
  return describedMember(item)?.example_question || null
}

export function TryInChat({ question }: { question: string }) {
  return (
    <Button asChild variant="secondary" size="small">
      <AppLink href={chatHref(question)}>Try in chat</AppLink>
    </Button>
  )
}

function CanDo({ source, brand }: { source: ConnectionSource; brand: string }) {
  const access = accessText(source.access_level ?? null)
  if (!access) return null
  const lines = source.can_do ?? []
  return (
    <SidePanelSection title={`What ${brand} can do`} description={access}>
      {lines.length > 0 && (
        <ul className="tw:list-disc tw:pl-5 tw:text-sm">
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
      {source.access_level === 'view' && source.cannot_do && (
        <p className="tw:text-sm tw:text-muted-foreground">{source.cannot_do}</p>
      )}
    </SidePanelSection>
  )
}

function signInNote(source: ConnectionSource, brand: string): string {
  const how =
    source.auth_kind === 'oauth'
      ? 'You will sign in with your own account.'
      : 'You will paste a token from your own account.'
  return `${how} Your administrator decided what ${brand} may do with it.`
}

function MemberSignIn({ source }: { source: ConnectionSource }) {
  const state = sourceSignIn(source)
  return state ? <SignInStatus state={state} /> : null
}

function SignIn({ source, ...rest }: SignInProps) {
  return (
    <div id={`source-${source.id}`} className="tw:flex tw:flex-col tw:gap-2">
      <ConnectionSignIn source={source} {...rest} />
      {source.auth_kind === 'secret' && source.can_act && (
        <p className="tw:text-xs tw:text-muted-foreground">
          Your token is encrypted and used only for your own requests. Admins cannot see it.
        </p>
      )}
    </div>
  )
}

function SourceSections({ item, ...rest }: Omit<ToolPanelProps, 'focusSource'>) {
  const described = describedMember(item)
  if (!described) return null
  const anyStored = item.members.some((m) => m.stored)
  return (
    <>
      <CanDo source={described} brand={rest.brand} />
      {described.example_question && (
        <SidePanelSection title="Try asking">
          <p className="tw:text-sm">“{described.example_question}”</p>
        </SidePanelSection>
      )}
      {!anyStored && (
        <p className="tw:text-sm tw:text-muted-foreground">{signInNote(described, rest.brand)}</p>
      )}
      {item.kind === 'family' ? (
        item.members.map((member) => (
          <SidePanelSection
            key={member.id}
            title={member.family_label || sourceName(member)}
            end={<MemberSignIn source={member} />}
          >
            <SignIn source={member} {...rest} />
          </SidePanelSection>
        ))
      ) : (
        <SidePanelSection
          title="Your connection"
          end={item.signIn && <SignInStatus state={item.signIn} />}
        >
          <SignIn source={described} {...rest} />
        </SidePanelSection>
      )}
    </>
  )
}

function technicalFacts(item: ToolItem): Fact[] {
  if (item.kind === 'credential') return [{ label: 'Sign-in method', value: 'Google account' }]
  const first = item.members[0]
  if (!first) return []
  return [
    {
      label: 'Sign-in method',
      value: first.auth_kind === 'oauth' ? 'Your own account (OAuth)' : 'Token',
    },
    { label: 'Internal name', value: item.members.map((m) => m.name).join(', ') },
    { label: 'Access', value: accessText(item.access) ?? 'No actions enabled yet' },
  ]
}

export function ToolPanel({ focusSource, ...props }: ToolPanelProps) {
  const { item } = props
  useEffect(() => {
    if (!focusSource) return
    const timer = window.setTimeout(() => {
      document
        .getElementById(`source-${focusSource}`)
        ?.querySelector<HTMLInputElement>('input')
        ?.focus()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [focusSource, item.key])
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      {item.summary && <p className="tw:text-sm">{item.summary}</p>}
      {item.kind === 'credential' && item.credential ? (
        <SidePanelSection
          title="Your connection"
          end={item.signIn && <SignInStatus state={item.signIn} />}
        >
          <SourceCredentialSignIn
            credential={item.credential}
            brand={props.brand}
            client={props.client}
            onChanged={props.onChanged}
          />
        </SidePanelSection>
      ) : (
        <SourceSections {...props} />
      )}
      <Collapsible>
        <Collapsible.Trigger asChild>
          <ButtonInline color="link">Technical details</ButtonInline>
        </Collapsible.Trigger>
        <Collapsible.Content>
          <FactList facts={technicalFacts(item)} layout="columns" />
        </Collapsible.Content>
      </Collapsible>
    </div>
  )
}
