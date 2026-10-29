import {
  Alert,
  Button,
  ButtonInline,
  Checkbox,
  copyToClipboard,
  CopyField,
  FormGroup,
  Label,
  Modal,
  RadioGroup,
  Select,
  Tabs,
  TabsContent,
  TooltipProvider,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns/StateView'
import {
  AUTH_HEADER_HELP,
  authHeaderFrom,
  channelItems,
  DEFAULT_INSTRUCTION,
  DIGEST_ITEMS,
  initialChannel,
  NEW_CHANNEL,
  QUICK_DIGEST,
  quickPlan,
  suggestName,
  SURFACE_NOT_CONFIGURED,
  SURFACE_NOT_LINKED,
  SURFACE_READY,
  surfaceState,
  WATCH_CHANNEL_KEYS,
  WATCH_EVENTS,
  watchChannelApi,
  watchErrorText,
  type ChannelKind,
  type Surface,
  type WatchChannel,
  type WatchChannelCreate,
  type WatchChannelsResponse,
  type WatchEvent,
} from './watchChannelApi'

export interface WatchChannelDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: ApiClient
  artifact: { id: string; title: string }
  onWatched: (channelId: string, madeDefault: boolean, events: WatchEvent[]) => void
  quick?: boolean
}

const SECTION_TITLE = 'tw:m-0 tw:text-sm tw:font-medium'
const NOTE = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function WatchChannelDialog({
  open,
  onOpenChange,
  client,
  artifact,
  onWatched,
  quick = false,
}: WatchChannelDialogProps) {
  const api = watchChannelApi(client)
  const [secret, setSecret] = useState<string | null>(null)

  const channels = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.channels,
    queryFn: api.channels,
    enabled: open,
  })
  const agents = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.agents,
    queryFn: api.agents,
    enabled: open,
    retry: false,
  })

  return (
    <>
      <Modal open={open} onOpenChange={onOpenChange}>
        <Modal.Content size="medium" data-agnes-spa-portal="">
          {quick ? (
            <Modal.Header description={artifact.title}>Tell me when this changes?</Modal.Header>
          ) : (
            <Modal.Header
              description={
                <>
                  {artifact.title} — where should its changes go? Your choice is reused for the next
                  artifact you watch.
                </>
              }
            >
              Watch this artifact
            </Modal.Header>
          )}
          {open && (
            <WatchForm
              api={api}
              artifactId={artifact.id}
              quick={quick}
              channels={channels.data}
              channelsError={channels.error}
              agents={agents.data}
              agentsFailed={agents.isError || channels.data?.agent_runs_available === false}
              refreshAgents={async () => (await agents.refetch()).data ?? []}
              refreshChannels={() => channels.refetch()}
              onCancel={() => onOpenChange(false)}
              onSecret={setSecret}
              onDone={(channelId, madeDefault, events) => {
                onOpenChange(false)
                onWatched(channelId, madeDefault, events)
              }}
            />
          )}
        </Modal.Content>
      </Modal>
      <WebhookGuideDialog
        secret={secret}
        title="Channel created"
        onOpenChange={(next) => !next && setSecret(null)}
      />
    </>
  )
}

interface WatchFormProps {
  api: ReturnType<typeof watchChannelApi>
  artifactId: string
  quick: boolean
  channels: WatchChannelsResponse | undefined
  channelsError: unknown
  agents: { id: string; name: string }[] | undefined
  agentsFailed: boolean
  refreshAgents: () => Promise<{ id: string; name: string }[]>
  refreshChannels: () => Promise<unknown>
  onCancel: () => void
  onSecret: (secret: string) => void
  onDone: (channelId: string, madeDefault: boolean, events: WatchEvent[]) => void
}

function WatchForm({
  api,
  artifactId,
  quick,
  channels,
  channelsError,
  agents,
  agentsFailed,
  refreshAgents,
  refreshChannels,
  onCancel,
  onSecret,
  onDone,
}: WatchFormProps) {
  const ids = {
    channel: useId(),
    kind: useId(),
    agent: useId(),
    instruction: useId(),
    deliver: useId(),
    url: useId(),
    headerName: useId(),
    headerValue: useId(),
    digest: useId(),
    name: useId(),
    events: useId(),
  }
  const known: WatchChannel[] = channels?.data ?? []
  const [channel, setChannel] = useState<string | null>(null)
  const [kind, setKind] = useState<ChannelKind>('agent')
  const [agentId, setAgentId] = useState('')
  const [instruction, setInstruction] = useState(DEFAULT_INSTRUCTION)
  const [deliverTo, setDeliverTo] = useState<Surface>('agnes')
  const [url, setUrl] = useState('')
  const [headerName, setHeaderName] = useState('')
  const [headerValue, setHeaderValue] = useState('')
  const [digest, setDigest] = useState('15')
  const [name, setName] = useState<string | null>(null)
  const [events, setEvents] = useState<Record<WatchEvent, boolean>>({
    version: true,
    comment: true,
  })
  const [error, setError] = useState<string | null>(null)
  const [created, setCreated] = useState<{ id: string; name: string } | null>(null)
  const [createError, setCreateError] = useState<string | null>(null)
  const [busy, setBusy] = useState<'submit' | 'create' | 'refresh' | null>(null)
  const [copied, setCopied] = useState(false)
  const [advanced, setAdvanced] = useState(false)

  const picked = channel ?? (channels ? initialChannel(known, channels.default_channel_id) : null)
  const isNew = picked === NEW_CHANNEL
  const shownName = name ?? suggestName(kind, known)
  const agentRows = useMemo(() => agents ?? [], [agents])
  const hasAgents = !agentsFailed && agentRows.length > 0

  useEffect(() => {
    if (agentsFailed) setKind('url')
  }, [agentsFailed])

  useEffect(() => {
    const first = agentRows[0]
    if (first && !agentRows.some((a) => a.id === agentId)) setAgentId(first.id)
  }, [agentRows, agentId])

  useEffect(() => {
    if (channelsError) setError(watchErrorText(channelsError, 'Could not load your channels'))
  }, [channelsError])

  const surfaces = channels?.surface_status
  useEffect(() => {
    if (deliverTo !== 'agnes' && surfaceState(surfaces, deliverTo) !== 'ready')
      setDeliverTo('agnes')
  }, [surfaces, deliverTo])

  const refresh = async () => {
    setBusy('refresh')
    try {
      await refreshAgents()
    } finally {
      setBusy(null)
    }
  }

  const createAgent = async () => {
    setBusy('create')
    setCreateError(null)
    try {
      const agent = await api.createAgent(DEFAULT_INSTRUCTION)
      await refreshAgents()
      setAgentId(agent.id)
      setCreated(agent)
    } catch (e) {
      setCreated(null)
      setCreateError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const createChannel = async (): Promise<string> => {
    const body: WatchChannelCreate = {
      name: shownName.trim(),
      target_kind: kind,
      digest_minutes: parseInt(digest, 10) || 0,
      deliver_to: 'agnes',
      is_default: false,
    }
    if (!body.name) throw new Error('Give it a name, so you can pick it again.')
    if (kind === 'url') {
      body.url = url.trim()
      if (!body.url) throw new Error("Enter the receiver's URL.")
      const authHeader = authHeaderFrom(headerName, headerValue)
      if (authHeader) body.auth_header = authHeader
    } else {
      body.agent = agentId
      body.instruction = instruction.trim()
      body.deliver_to = deliverTo
      if (!body.agent || !hasAgents)
        throw new Error('Create a watcher agent first, then refresh the list.')
      if (!body.instruction) throw new Error('Tell your agent what to do with each change.')
    }
    const made = await api.createChannel(body)
    if (made.secret) onSecret(made.secret)
    setChannel(made.id)
    void refreshChannels()
    return made.id
  }

  const plan =
    channels && (agents !== undefined || agentsFailed)
      ? quickPlan(known, channels.default_channel_id, agentRows, agentsFailed)
      : null
  const showAdvanced = !quick || advanced || plan?.kind === 'none'

  const quickSubmit = async () => {
    if (!plan || plan.kind === 'none') return
    setError(null)
    setBusy('submit')
    const chosen: WatchEvent[] = ['version', 'comment']
    try {
      let channelId: string
      if (plan.kind === 'channel') channelId = plan.channelId
      else {
        const agent = plan.agentId ?? (await api.createAgent(DEFAULT_INSTRUCTION)).id
        const made = await api.createChannel({
          name: suggestName('agent', known),
          target_kind: 'agent',
          agent,
          instruction: DEFAULT_INSTRUCTION,
          deliver_to: 'agnes',
          digest_minutes: QUICK_DIGEST,
          is_default: false,
        })
        channelId = made.id
        void refreshChannels()
      }
      await api.watch(artifactId, channelId, chosen)
      const madeDefault = await api.makeDefault(channelId).then(
        () => true,
        () => false,
      )
      onDone(channelId, madeDefault, chosen)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const submit = async () => {
    setError(null)
    const chosen = WATCH_EVENTS.filter((e) => events[e.value]).map((e) => e.value)
    if (!chosen.length) return setError('Pick at least one kind of change.')
    setBusy('submit')
    try {
      const channelId = picked && !isNew ? picked : await createChannel()
      await api.watch(artifactId, channelId, chosen)
      const madeDefault = await api.makeDefault(channelId).then(
        () => true,
        () => false,
      )
      onDone(channelId, madeDefault, chosen)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const copyInstruction = async () => {
    await copyToClipboard(DEFAULT_INSTRUCTION)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <>
      <Modal.Body>
        <div className="tw:flex tw:flex-col tw:gap-4">
          {quick && (
            <>
              {plan ? (
                (!showAdvanced || plan.kind === 'none') && (
                  <p className={NOTE} aria-live="polite">
                    {plan.summary}
                  </p>
                )
              ) : (
                <StateView state="loading" message="Loading your channels…" />
              )}
              <div>
                <ButtonInline
                  aria-expanded={showAdvanced}
                  disabled={plan?.kind === 'none'}
                  onClick={() => setAdvanced((v) => !v)}
                >
                  {showAdvanced ? 'Fewer options' : 'More options'}
                </ButtonInline>
              </div>
            </>
          )}
          {showAdvanced && (
            <>
              <FormGroup>
                <Label htmlFor={ids.channel}>Where changes go</Label>
                <Select
                  id={ids.channel}
                  items={
                    channels
                      ? channelItems(known, channels.default_channel_id)
                      : [{ value: '', label: 'Loading your channels…' }]
                  }
                  value={picked ?? ''}
                  disabled={!channels}
                  onValueChange={setChannel}
                />
              </FormGroup>

              {isNew && (
                <>
                  <div className="tw:flex tw:flex-col tw:gap-2">
                    <p id={ids.kind} className={SECTION_TITLE}>
                      What happens on a change
                    </p>
                    <RadioGroup<ChannelKind>
                      variant="radio-block"
                      aria-labelledby={ids.kind}
                      value={kind}
                      onValueChange={setKind}
                    >
                      <RadioGroup.Item
                        value="agent"
                        description="It reads the change and writes you a short note about what it means."
                      >
                        My agent
                      </RadioGroup.Item>
                      <RadioGroup.Item
                        value="url"
                        description="Agnes sends a signed notice to a system of yours."
                      >
                        A URL
                      </RadioGroup.Item>
                    </RadioGroup>
                  </div>

                  {kind === 'agent' && (
                    <div className="tw:flex tw:flex-col tw:gap-4">
                      {hasAgents && (
                        <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-2">
                          <FormGroup className="tw:min-w-0 tw:flex-1">
                            <Label htmlFor={ids.agent}>Agent</Label>
                            <Select
                              id={ids.agent}
                              items={agentRows.map((a) => ({ value: a.id, label: a.name }))}
                              value={agentId}
                              onValueChange={setAgentId}
                            />
                          </FormGroup>
                          <Button
                            type="button"
                            variant="secondary"
                            disabled={busy === 'refresh'}
                            onClick={() => void refresh()}
                          >
                            Refresh agents
                          </Button>
                        </div>
                      )}
                      {created && (
                        <p className={NOTE}>
                          Created {created.name} and selected it.{' '}
                          <a href={`/agents?open=${encodeURIComponent(created.id)}`}>
                            Review it in the agent builder
                          </a>
                        </p>
                      )}
                      {createError && <Alert variant="error">{createError}</Alert>}
                      {!hasAgents && agents !== undefined && !agentsFailed && (
                        <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:bg-muted tw:p-4">
                          <p className={SECTION_TITLE}>Create a watcher agent</p>
                          <p className={NOTE}>
                            An agent reads each change and tells you what it means. You have none
                            yet — one click creates <strong>Artifact watcher</strong> with this
                            instruction and selects it here. You can fine-tune it later in the agent
                            builder.
                          </p>
                          <p className="tw:m-0 tw:text-sm tw:italic">{DEFAULT_INSTRUCTION}</p>
                          <div className="tw:flex tw:flex-wrap tw:gap-2">
                            <Button
                              type="button"
                              variant="primary"
                              disabled={busy === 'create'}
                              onClick={() => void createAgent()}
                            >
                              Create a watcher agent
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              onClick={() => void copyInstruction()}
                            >
                              {copied ? 'Copied' : 'Copy instruction'}
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy === 'refresh'}
                              onClick={() => void refresh()}
                            >
                              Refresh agents
                            </Button>
                          </div>
                        </div>
                      )}
                      {agentsFailed && (
                        <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:bg-muted tw:p-4">
                          <p className={SECTION_TITLE}>Agents are turned off here</p>
                          <p className={NOTE}>
                            Agents cannot run on this instance, so a change cannot reach one. Use a
                            URL instead, or ask an admin.
                          </p>
                          <div>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy === 'refresh'}
                              onClick={() => void refresh()}
                            >
                              Refresh agents
                            </Button>
                          </div>
                        </div>
                      )}
                      <FormGroup>
                        <Label htmlFor={ids.instruction}>
                          What your agent does with each change
                        </Label>
                        <FormGroup.Textarea
                          id={ids.instruction}
                          minRows={3}
                          maxLength={4000}
                          value={instruction}
                          onValueChange={setInstruction}
                        />
                      </FormGroup>
                      <div className="tw:flex tw:flex-col tw:gap-2">
                        <p id={ids.deliver} className={SECTION_TITLE}>
                          Where your agent's answer goes
                        </p>
                        <p className={NOTE}>
                          Your agent reads the change and writes you a short note; choose where that
                          note arrives.
                        </p>
                        <RadioGroup<Surface>
                          variant="radio-block"
                          aria-labelledby={ids.deliver}
                          value={deliverTo}
                          onValueChange={setDeliverTo}
                        >
                          <RadioGroup.Item
                            value="agnes"
                            description={
                              <>
                                Your Inbox and the agent's conversation history —{' '}
                                <a href="/chats">see your conversations</a>.
                              </>
                            }
                          >
                            Agnes
                          </RadioGroup.Item>
                          {(['telegram', 'slack'] as const).map((s) => {
                            const state = surfaceState(surfaces, s)
                            return (
                              <RadioGroup.Item
                                key={s}
                                value={s}
                                disabled={state !== 'ready'}
                                description={<SurfaceNote surface={s} state={state} />}
                              >
                                {s === 'telegram' ? 'Telegram' : 'Slack'}
                              </RadioGroup.Item>
                            )
                          })}
                        </RadioGroup>
                      </div>
                    </div>
                  )}

                  {kind === 'url' && (
                    <FormGroup>
                      <Label htmlFor={ids.url}>Receiver URL</Label>
                      <FormGroup.TextInput
                        id={ids.url}
                        placeholder="https://example.com/hooks/agnes"
                        autoComplete="off"
                        value={url}
                        onValueChange={setUrl}
                      />
                    </FormGroup>
                  )}

                  {kind === 'url' && (
                    <FormGroup>
                      <Label htmlFor={ids.headerName}>Auth header name (optional)</Label>
                      <FormGroup.TextInput
                        id={ids.headerName}
                        placeholder="Authorization"
                        autoComplete="off"
                        maxLength={64}
                        value={headerName}
                        onValueChange={setHeaderName}
                      />
                    </FormGroup>
                  )}

                  {kind === 'url' && (
                    <FormGroup>
                      <Label htmlFor={ids.headerValue}>Auth header value (optional)</Label>
                      <FormGroup.TextInput
                        id={ids.headerValue}
                        type="password"
                        placeholder="Bearer …"
                        autoComplete="new-password"
                        value={headerValue}
                        onValueChange={setHeaderValue}
                      />
                      <FormGroup.Help>{AUTH_HEADER_HELP}</FormGroup.Help>
                    </FormGroup>
                  )}

                  <FormGroup>
                    <Label htmlFor={ids.digest}>Send</Label>
                    <Select
                      id={ids.digest}
                      items={DIGEST_ITEMS}
                      value={digest}
                      onValueChange={setDigest}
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
                      value={shownName}
                      onValueChange={setName}
                    />
                    <FormGroup.Help>To pick it again for the next artifact.</FormGroup.Help>
                  </FormGroup>
                </>
              )}

              <div
                className="tw:flex tw:flex-col tw:gap-2"
                role="group"
                aria-labelledby={ids.events}
              >
                <p id={ids.events} className={SECTION_TITLE}>
                  Tell me about
                </p>
                {WATCH_EVENTS.map((e) => (
                  <Checkbox
                    key={e.value}
                    variant="boxed"
                    description={e.description}
                    checked={events[e.value]}
                    onCheckedChange={(checked: boolean) =>
                      setEvents((prev) => ({ ...prev, [e.value]: checked }))
                    }
                  >
                    {e.title}
                  </Checkbox>
                ))}
              </div>
            </>
          )}

          {error && <Alert variant="error">{error}</Alert>}
        </div>
      </Modal.Body>
      <Modal.Footer>
        <Button type="button" variant="invisible" onClick={onCancel}>
          {quick ? 'Not now' : 'Cancel'}
        </Button>
        <Button
          type="button"
          variant="primary"
          disabled={busy === 'submit' || !channels || (!showAdvanced && !plan)}
          onClick={() => void (showAdvanced ? submit() : quickSubmit())}
        >
          {quick ? (busy === 'submit' ? 'Watching…' : 'Watch') : 'Watch this artifact'}
        </Button>
      </Modal.Footer>
    </>
  )
}

function SurfaceNote({ surface, state }: { surface: 'telegram' | 'slack'; state: string }) {
  if (state === 'ready') return <>{SURFACE_READY[surface]}</>
  if (state === 'not_linked') {
    const hint = SURFACE_NOT_LINKED[surface]
    return hint.href ? <a href={hint.href}>{hint.text}</a> : <>{hint.text}</>
  }
  return <>{SURFACE_NOT_CONFIGURED[surface]}</>
}

const SNIPPETS = {
  python: `import hashlib
import hmac

SECRET = "whsec_your-secret"  # the secret shown once


def verify(raw_body: bytes, signature_header: str) -> bool:
    expected = "sha256=" + hmac.new(SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header or "")

# Flask: verify(request.get_data(), request.headers.get("x-agnes-signature"))`,
  node: `const crypto = require("crypto");

const SECRET = "whsec_your-secret"; // the secret shown once

function verify(rawBody, signatureHeader) {
  const expected = "sha256=" + crypto.createHmac("sha256", SECRET).update(rawBody).digest("hex");
  const a = Buffer.from(expected);
  const b = Buffer.from(signatureHeader || "");
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

// Express: app.post("/hook", express.raw({ type: "application/json" }),
//   (req, res) => res.sendStatus(verify(req.body, req.get("x-agnes-signature")) ? 204 : 401));`,
  shell: `SECRET='whsec_your-secret'
# body.json holds the raw request body, byte for byte
echo "sha256=$(openssl dgst -sha256 -hmac "$SECRET" -hex < body.json | sed 's/^.* //')"
# compare the output with the x-agnes-signature header`,
}

const SAMPLE_DELIVERY = `POST /your/receiver
content-type: application/json
x-agnes-signature: sha256=3f9a…

{"artifact_id":"…","event":"artifact.changed","event_id":"evt_…","kinds":["version"],"ts":"2026-09-23T12:00:00+00:00","url":"https://<reader host>/p/<share_id>"}`

const LANGUAGES = [
  { value: 'python', title: 'Python' },
  { value: 'node', title: 'Node.js' },
  { value: 'shell', title: 'Shell' },
] as const

type Language = (typeof LANGUAGES)[number]['value']

export interface WebhookGuideDialogProps {
  secret: string | null
  title: string
  onOpenChange: (open: boolean) => void
}

export function WebhookGuideDialog({ secret, title, onOpenChange }: WebhookGuideDialogProps) {
  const [language, setLanguage] = useState<Language>('python')
  return (
    <Modal open={secret !== null} onOpenChange={onOpenChange}>
      <Modal.Content size="medium" data-agnes-spa-portal="">
        <Modal.Header>{title}</Modal.Header>
        <Modal.Body>
          <TooltipProvider>
            <div className="tw:flex tw:flex-col tw:gap-3">
              <CopyField.Root value={secret ?? ''} mono>
                <CopyField.Label>Signing secret</CopyField.Label>
                <CopyField.Box>
                  <CopyField.Children>{secret}</CopyField.Children>
                  <CopyField.Button />
                </CopyField.Box>
                <CopyField.Footer>
                  Shown only once. If you lose it, delete the webhook and create it again.
                </CopyField.Footer>
              </CopyField.Root>

              <p className={SECTION_TITLE}>What it's for</p>
              <p className="tw:m-0 tw:text-sm">
                It lets your receiver check that a delivery really came from Agnes and was not
                altered on the way.
              </p>

              <p className={SECTION_TITLE}>How to verify</p>
              <p className="tw:m-0 tw:text-sm">
                Every delivery carries an <code>x-agnes-signature</code> header:{' '}
                <code>sha256=</code> followed by the hex HMAC-SHA256 of the{' '}
                <strong>raw request body</strong>, keyed with the secret. Compute the same over the
                bytes you received — before any JSON parsing — and compare in constant time.
              </p>
              <Tabs
                triggers={LANGUAGES}
                value={language}
                onValueChange={setLanguage}
                aria-label="Language"
              >
                {LANGUAGES.map((l) => (
                  <TabsContent key={l.value} value={l.value}>
                    <CopyField.Root value={SNIPPETS[l.value]} mono maxLines={16}>
                      <CopyField.Box>
                        <CopyField.Children>{SNIPPETS[l.value]}</CopyField.Children>
                        <CopyField.Button />
                      </CopyField.Box>
                    </CopyField.Root>
                  </TabsContent>
                ))}
              </Tabs>

              <p className={SECTION_TITLE}>What a delivery looks like</p>
              <pre className="tw:m-0 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
                {SAMPLE_DELIVERY}
              </pre>
              <p className={NOTE}>
                For a quick test with webhook.site or a similar request inspector you can ignore the
                secret.
              </p>
            </div>
          </TooltipProvider>
        </Modal.Body>
        <Modal.Footer>
          <Button type="button" variant="primary" onClick={() => onOpenChange(false)}>
            Close
          </Button>
        </Modal.Footer>
      </Modal.Content>
    </Modal>
  )
}
