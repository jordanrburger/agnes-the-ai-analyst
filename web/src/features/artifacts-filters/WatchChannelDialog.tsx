import {
  Alert,
  Button,
  ButtonInline,
  Checkbox,
  CopyField,
  FormGroup,
  Label,
  Modal,
  Select,
  Tabs,
  TabsContent,
  TooltipProvider,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns/StateView'
import { ChannelFields } from './ChannelFields'
import { useChannelDraft } from './useChannelDraft'
import {
  channelItems,
  DEFAULT_INSTRUCTION,
  initialChannel,
  NEW_CHANNEL,
  QUICK_DIGEST,
  quickPlan,
  suggestName,
  WATCH_CHANNEL_KEYS,
  WATCH_EVENTS,
  watchChannelApi,
  watchErrorText,
  type WatchChannel,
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
  const ids = { channel: useId(), events: useId() }
  const known: WatchChannel[] = channels?.data ?? []
  const [channel, setChannel] = useState<string | null>(null)
  const [events, setEvents] = useState<Record<WatchEvent, boolean>>({
    version: true,
    comment: true,
  })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const draft = useChannelDraft({
    api,
    channels: known,
    surfaces: channels?.surface_status,
    agents,
    agentsFailed,
    refreshAgents,
  })

  const picked = channel ?? (channels ? initialChannel(known, channels.default_channel_id) : null)
  const isNew = picked === NEW_CHANNEL

  useEffect(() => {
    if (channelsError) setError(watchErrorText(channelsError, 'Could not load your channels'))
  }, [channelsError])

  const createChannel = async (): Promise<string> => {
    const made = await draft.create()
    if (made.secret) onSecret(made.secret)
    setChannel(made.id)
    void refreshChannels()
    return made.id
  }

  const plan =
    channels && (agents !== undefined || agentsFailed)
      ? quickPlan(known, channels.default_channel_id, agents ?? [], agentsFailed)
      : null
  const showAdvanced = !quick || advanced || plan?.kind === 'none'

  const quickSubmit = async () => {
    if (!plan || plan.kind === 'none') return
    setError(null)
    setBusy(true)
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
      setBusy(false)
    }
  }

  const submit = async () => {
    setError(null)
    const chosen = WATCH_EVENTS.filter((e) => events[e.value]).map((e) => e.value)
    if (!chosen.length) return setError('Pick at least one kind of change.')
    setBusy(true)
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
      setBusy(false)
    }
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

              {isNew && <ChannelFields draft={draft} />}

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
          disabled={busy || (!!channels && !showAdvanced && !plan)}
          disabledReason={channels ? undefined : 'Waiting for your channels to load.'}
          onClick={() => void (showAdvanced ? submit() : quickSubmit())}
        >
          {quick ? (busy ? 'Watching…' : 'Watch') : 'Watch this artifact'}
        </Button>
      </Modal.Footer>
    </>
  )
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
              {secret ? (
                <CopyField.Root value={secret} mono>
                  <CopyField.Label>Signing secret</CopyField.Label>
                  <CopyField.Box>
                    <CopyField.Children>{secret}</CopyField.Children>
                    <CopyField.Button />
                  </CopyField.Box>
                  <CopyField.Footer>
                    Shown only once. If you lose it, delete the webhook and create it again.
                  </CopyField.Footer>
                </CopyField.Root>
              ) : (
                <p className={NOTE}>
                  The signing secret was shown once, when the webhook was created. If you lost it,
                  remove the webhook and add it again.
                </p>
              )}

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
