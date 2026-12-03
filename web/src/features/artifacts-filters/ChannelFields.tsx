import { Alert, Button, Combobox, FormGroup, Label, RadioGroup, Select } from '@keboola/design'
import { useId } from 'react'
import { AppLink, matchesAllTerms } from '../../patterns'
import { HEADER_BOUND_TO_URL, type ChannelDraft, type HeaderMode } from './useChannelDraft'
import {
  AUTH_HEADER_HELP,
  DEFAULT_INSTRUCTION,
  DIGEST_ITEMS,
  GOOGLE_CHAT_OFF,
  surfaceLabels,
  SURFACE_NOT_CONFIGURED,
  SURFACE_NOT_LINKED,
  surfaceNotReachable,
  surfaceReady,
  pushSurfaces,
  surfaceState,
  type ChannelKind,
  type PushSurface,
  type Surface,
} from './watchChannelApi'
import { useBrand } from '../../brand'

const SECTION_TITLE = 'tw:m-0 tw:text-sm tw:font-medium'
const NOTE = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function ChannelFields({ draft }: { draft: ChannelDraft }) {
  const brand = useBrand()
  const ids = {
    kind: useId(),
    agent: useId(),
    instruction: useId(),
    deliver: useId(),
    url: useId(),
    headerName: useId(),
    headerValue: useId(),
    headerMode: useId(),
    digest: useId(),
    name: useId(),
  }
  const agentItems = draft.agentRows.map((a) => ({ value: a.id, label: a.name }))
  const refreshButton = (
    <Button
      type="button"
      variant="secondary"
      disabled={draft.busy === 'refresh'}
      onClick={() => void draft.refresh()}
    >
      Refresh agents
    </Button>
  )

  const picking = !draft.editing
  const storedHeader = draft.editing?.auth_header_set
    ? (draft.editing.auth_header_name ?? 'the header')
    : null

  return (
    <>
      {picking && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p id={ids.kind} className={SECTION_TITLE}>
            What happens on a change
          </p>
          <RadioGroup<ChannelKind>
            variant="radio-block"
            aria-labelledby={ids.kind}
            value={draft.kind}
            onValueChange={draft.setKind}
          >
            <RadioGroup.Item
              value="agent"
              description="It reads the change and writes you a short note about what it means."
            >
              My agent
            </RadioGroup.Item>
            <RadioGroup.Item
              value="url"
              description={`${brand.full} sends a signed notice to a system of yours.`}
            >
              A URL
            </RadioGroup.Item>
          </RadioGroup>
        </div>
      )}

      {draft.kind === 'agent' && (
        <div className="tw:flex tw:flex-col tw:gap-4">
          {picking && draft.hasAgents && (
            <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-2">
              <FormGroup className="tw:min-w-0 tw:flex-1">
                <Label htmlFor={ids.agent}>Agent</Label>
                <Combobox<{ value: string; label: string }>
                  id={ids.agent}
                  items={agentItems}
                  value={agentItems.find((a) => a.value === draft.agentId) ?? null}
                  allowClear={false}
                  filter={(item, query) => matchesAllTerms(item.label, query)}
                  itemToStringLabel={(item) => item.label}
                  isItemEqualToValue={(a, b) => a.value === b.value}
                  onValueChange={(next) => {
                    if (next) draft.setAgentId(next.value)
                  }}
                />
              </FormGroup>
              {refreshButton}
            </div>
          )}
          {picking && draft.created && (
            <p className={NOTE}>
              Created {draft.created.name} and selected it.{' '}
              <AppLink href={`/agents?open=${encodeURIComponent(draft.created.id)}`}>
                Review the agent
              </AppLink>
            </p>
          )}
          {draft.createError && <Alert variant="error">{draft.createError}</Alert>}
          {picking && !draft.hasAgents && draft.agents !== undefined && !draft.agentsFailed && (
            <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:bg-muted tw:p-4">
              <p className={SECTION_TITLE}>Create a watcher agent</p>
              <p className={NOTE}>
                An agent reads each change and tells you what it means. You have none yet — one
                click creates <strong>Artifact watcher</strong> with this instruction and selects it
                here. You can fine-tune it later on the Agents page.
              </p>
              <p className="tw:m-0 tw:text-sm tw:italic">{DEFAULT_INSTRUCTION}</p>
              <div className="tw:flex tw:flex-wrap tw:gap-2">
                <Button
                  type="button"
                  variant="primary"
                  disabled={draft.busy === 'create'}
                  onClick={() => void draft.createAgent()}
                >
                  Create a watcher agent
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void draft.copyInstruction()}
                >
                  {draft.copied ? 'Copied' : 'Copy instruction'}
                </Button>
                {refreshButton}
              </div>
            </div>
          )}
          {picking && draft.agentsFailed && (
            <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:bg-muted tw:p-4">
              <p className={SECTION_TITLE}>Agents are turned off here</p>
              <p className={NOTE}>
                Agents cannot run on this instance, so a change cannot reach one. Use a URL instead,
                or ask an admin.
              </p>
              <div>{refreshButton}</div>
            </div>
          )}
          <FormGroup>
            <Label htmlFor={ids.instruction}>What your agent does with each change</Label>
            <FormGroup.Textarea
              id={ids.instruction}
              minRows={3}
              maxLength={4000}
              value={draft.instruction}
              onValueChange={draft.setInstruction}
            />
          </FormGroup>
          <div className="tw:flex tw:flex-col tw:gap-2">
            <p id={ids.deliver} className={SECTION_TITLE}>
              Where your agent's answer goes
            </p>
            <p className={NOTE}>
              Your agent reads the change and writes you a short note; choose where that note
              arrives.
            </p>
            <RadioGroup<Surface>
              variant="radio-block"
              aria-labelledby={ids.deliver}
              value={draft.deliverTo}
              onValueChange={draft.setDeliverTo}
            >
              <RadioGroup.Item
                value="agnes"
                description={
                  <>
                    Your Inbox and the agent's conversation history —{' '}
                    <AppLink href="/chats">see your conversations</AppLink>.
                  </>
                }
              >
                {brand.full}
              </RadioGroup.Item>
              {pushSurfaces(draft.surfaces, draft.deliverTo).map((s) => {
                const state = surfaceState(draft.surfaces, s)
                return (
                  <RadioGroup.Item
                    key={s}
                    value={s}
                    disabled={state !== 'ready'}
                    description={
                      <SurfaceNote surface={s} state={state} offered={!!draft.surfaces?.[s]} />
                    }
                  >
                    {surfaceLabels(brand.full)[s]}
                  </RadioGroup.Item>
                )
              })}
            </RadioGroup>
          </div>
        </div>
      )}

      {draft.kind === 'url' && (
        <>
          <FormGroup>
            <Label htmlFor={ids.url}>Receiver URL</Label>
            <FormGroup.TextInput
              id={ids.url}
              placeholder="https://example.com/hooks/agnes"
              autoComplete="off"
              value={draft.url}
              onValueChange={draft.setUrl}
            />
          </FormGroup>
          {storedHeader && (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <p id={ids.headerMode} className={SECTION_TITLE}>
                Auth header
              </p>
              <RadioGroup<HeaderMode>
                aria-labelledby={ids.headerMode}
                value={draft.headerMode}
                onValueChange={draft.setHeaderMode}
              >
                <RadioGroup.Item value="keep">Keep {storedHeader}</RadioGroup.Item>
                <RadioGroup.Item value="replace">Replace it</RadioGroup.Item>
                <RadioGroup.Item value="remove">Remove it</RadioGroup.Item>
              </RadioGroup>
              {draft.urlChanged && draft.headerMode === 'keep' && (
                <p className={NOTE}>{HEADER_BOUND_TO_URL}</p>
              )}
            </div>
          )}
          {(!storedHeader || draft.headerMode === 'replace') && (
            <>
              <FormGroup>
                <Label htmlFor={ids.headerName}>
                  {storedHeader ? 'New auth header name' : 'Auth header name (optional)'}
                </Label>
                <FormGroup.TextInput
                  id={ids.headerName}
                  placeholder="Authorization"
                  autoComplete="off"
                  maxLength={64}
                  value={draft.headerName}
                  onValueChange={draft.setHeaderName}
                />
              </FormGroup>
              <FormGroup>
                <Label htmlFor={ids.headerValue}>
                  {storedHeader ? 'New auth header value' : 'Auth header value (optional)'}
                </Label>
                <FormGroup.TextInput
                  id={ids.headerValue}
                  type="password"
                  placeholder="Bearer …"
                  autoComplete="new-password"
                  value={draft.headerValue}
                  onValueChange={draft.setHeaderValue}
                />
                <FormGroup.Help>{AUTH_HEADER_HELP}</FormGroup.Help>
              </FormGroup>
            </>
          )}
        </>
      )}

      <FormGroup>
        <Label htmlFor={ids.digest}>Send</Label>
        <Select
          id={ids.digest}
          items={DIGEST_ITEMS}
          value={draft.digest}
          onValueChange={draft.setDigest}
        />
        <FormGroup.Help>
          Several changes arrive as one message — fewer pings and fewer agent runs.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={ids.name}>Name</Label>
        <FormGroup.TextInput
          id={ids.name}
          placeholder="Artifact watcher"
          autoComplete="off"
          maxLength={64}
          value={draft.shownName}
          onValueChange={draft.setName}
        />
        <FormGroup.Help>To pick it again for the next artifact.</FormGroup.Help>
      </FormGroup>
    </>
  )
}

function SurfaceNote({
  surface,
  state,
  offered,
}: {
  surface: PushSurface
  state: string
  offered: boolean
}) {
  const brand = useBrand()
  if (surface === 'google_chat' && !offered) return <>{GOOGLE_CHAT_OFF}</>
  if (state === 'ready') return <>{surfaceReady(brand.full)[surface]}</>
  if (state === 'not_linked') {
    const hint = SURFACE_NOT_LINKED[surface]
    return hint.href ? <AppLink href={hint.href}>{hint.text}</AppLink> : <>{hint.text}</>
  }
  if (state === 'not_reachable') return <>{surfaceNotReachable(brand.full)}</>
  return <>{SURFACE_NOT_CONFIGURED[surface]}</>
}
