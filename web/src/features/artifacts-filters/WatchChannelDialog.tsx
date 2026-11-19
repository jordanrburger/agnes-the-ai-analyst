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
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { useDialogOpenerFocus } from '../../patterns/DialogShell'
import { StateView } from '../../patterns/StateView'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { ChannelFields } from './ChannelFields'
import { useChannelDraft } from './useChannelDraft'
import {
  channelItems,
  DEFAULT_INSTRUCTION,
  describeChannel,
  initialChannel,
  NEW_CHANNEL,
  QUICK_DIGEST,
  quickPlan,
  suggestName,
  WATCH_CHANNEL_KEYS,
  watchChannelApi,
  watchEventsFor,
  watchErrorText,
  type ChannelKind,
  type WatchChannel,
  type WatchChannelsResponse,
  type WatchEvent,
} from './watchChannelApi'

export interface WatchChannelDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: ApiClient
  artifact: { id: string; title: string }
  agentProfiles: boolean
  canManage?: boolean
  quick?: boolean
  events?: WatchEvent[]
  onWatched: (
    channelId: string,
    isDefault: boolean,
    events: WatchEvent[],
    kind: ChannelKind,
  ) => void
}

const SECTION_TITLE = 'tw:m-0 tw:text-sm tw:font-medium'
const NOTE = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function WatchChannelDialog({
  open,
  onOpenChange,
  client,
  artifact,
  agentProfiles,
  canManage = false,
  quick = false,
  events: quickEvents,
  onWatched,
}: WatchChannelDialogProps) {
  const api = watchChannelApi(client)
  const queryClient = useQueryClient()
  const [secret, setSecret] = useState<string | null>(null)

  const channels = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.channels,
    queryFn: api.channels,
    enabled: open,
  })
  const agents = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.agents,
    queryFn: api.agents,
    enabled: open && agentProfiles,
    retry: false,
  })
  const watches = useQuery({
    queryKey: DETAIL_KEYS.watches(artifact.id),
    queryFn: () => artifactDetailApi(client).watches(artifact.id),
    enabled: open,
    retry: false,
  })
  const taken = watches.isSuccess
    ? new Set(watches.data.flatMap((w) => (w.channel_id ? [w.channel_id] : [])))
    : undefined

  const dialogFocus = useDialogOpenerFocus()

  return (
    <>
      <Modal open={open} onOpenChange={onOpenChange}>
        <Modal.Content size="medium" data-agnes-spa-portal="" {...dialogFocus}>
          {quick ? (
            <Modal.Header description={artifact.title}>Tell me when this changes?</Modal.Header>
          ) : (
            <Modal.Header description={<>{artifact.title} — where should its changes go?</>}>
              Follow this artifact
            </Modal.Header>
          )}
          {open && (
            <WatchForm
              api={api}
              artifactId={artifact.id}
              canManage={canManage}
              quick={quick}
              quickEvents={quickEvents}
              channels={channels.data}
              channelsError={channels.error}
              taken={taken}
              takenError={watches.error}
              retryTaken={() => void watches.refetch()}
              agents={agents.data}
              agentsFailed={
                !agentProfiles || agents.isError || channels.data?.agent_runs_available === false
              }
              refreshAgents={async () =>
                agentProfiles ? ((await agents.refetch()).data ?? []) : []
              }
              refreshChannels={() => channels.refetch()}
              onCancel={() => onOpenChange(false)}
              onSecret={setSecret}
              onDone={(channelId, isDefault, events, kind) => {
                void queryClient.invalidateQueries({
                  queryKey: DETAIL_KEYS.watches(artifact.id),
                  refetchType: 'none',
                })
                onOpenChange(false)
                onWatched(channelId, isDefault, events, kind)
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
  canManage: boolean
  quick: boolean
  quickEvents?: WatchEvent[]
  channels: WatchChannelsResponse | undefined
  channelsError: unknown
  taken: ReadonlySet<string> | undefined
  takenError: unknown
  retryTaken: () => void
  agents: { id: string; name: string }[] | undefined
  agentsFailed: boolean
  refreshAgents: () => Promise<{ id: string; name: string }[]>
  refreshChannels: () => Promise<unknown>
  onCancel: () => void
  onSecret: (secret: string) => void
  onDone: (channelId: string, isDefault: boolean, events: WatchEvent[], kind: ChannelKind) => void
}

const TAKEN_HINT = 'Already on this artifact'

const TAKEN_FAILED = 'Could not check which of your channels already watch this artifact.'

function WatchForm({
  api,
  artifactId,
  canManage,
  quick,
  quickEvents,
  channels,
  channelsError,
  taken,
  takenError,
  retryTaken,
  agents,
  agentsFailed,
  refreshAgents,
  refreshChannels,
  onCancel,
  onSecret,
  onDone,
}: WatchFormProps) {
  const ids = { channel: useId(), target: useId(), events: useId() }
  const known: WatchChannel[] = channels?.data ?? []
  const [channel, setChannel] = useState<string | null>(null)
  const startEvents = (): Record<WatchEvent, boolean> => {
    const chosen = quickEvents ?? ['version', 'comment']
    return {
      version: chosen.includes('version'),
      comment: chosen.includes('comment'),
      read: chosen.includes('read'),
      expiry: chosen.includes('expiry'),
    }
  }
  const [events, setEvents] = useState(startEvents)
  const offered = watchEventsFor(canManage && channels?.manager_events === true)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const quickMade = useRef<{ agent?: string; channel?: string }>({})
  const draft = useChannelDraft({
    api,
    channels: known,
    surfaces: channels?.surface_status,
    agents,
    agentsFailed,
    refreshAgents,
  })

  const ready = channels && taken
  const picked =
    channel ?? (ready ? initialChannel(known, channels.default_channel_id, taken) : null)
  const isNew = picked === NEW_CHANNEL
  const pickedChannel = known.find((c) => c.id === picked)
  const target =
    pickedChannel &&
    describeChannel(pickedChannel, Object.fromEntries((agents ?? []).map((a) => [a.id, a.name])))

  useEffect(() => {
    if (channelsError) setError(watchErrorText(channelsError, 'Could not load your channels'))
  }, [channelsError])

  const createChannel = async (): Promise<{ id: string; isDefault: boolean }> => {
    const made = await draft.create()
    if (made.secret) onSecret(made.secret)
    setChannel(made.id)
    void refreshChannels()
    return { id: made.id, isDefault: made.is_default === true }
  }

  const plan =
    channels && taken && (agents !== undefined || agentsFailed)
      ? quickPlan(known, channels.default_channel_id, agents ?? [], agentsFailed, taken)
      : null
  const showAdvanced = !quick || advanced || plan?.kind === 'none'
  const alreadyWatching =
    'You already watch this artifact. Use More options to add another channel.'

  const quickSubmit = async () => {
    if (!plan || plan.kind === 'none' || plan.kind === 'watching') return
    setError(null)
    setBusy(true)
    const chosen: WatchEvent[] = quickEvents ?? ['version', 'comment']
    try {
      let channelId: string
      let kind: ChannelKind = 'agent'
      if (plan.kind === 'channel') {
        channelId = plan.channelId
        kind = known.find((c) => c.id === channelId)?.target_kind === 'url' ? 'url' : 'agent'
      } else {
        const agent =
          plan.agentId ?? quickMade.current.agent ?? (await api.createAgent(DEFAULT_INSTRUCTION)).id
        quickMade.current.agent = agent
        const made = quickMade.current.channel
          ? { id: quickMade.current.channel }
          : await api.createChannel({
              name: suggestName('agent', known),
              target_kind: 'agent',
              agent,
              instruction: DEFAULT_INSTRUCTION,
              deliver_to: 'agnes',
              digest_minutes: QUICK_DIGEST,
              is_default: false,
            })
        quickMade.current.channel = made.id
        channelId = made.id
        void refreshChannels()
      }
      await api.watch(artifactId, channelId, chosen)
      const isDefault = await api.makeDefault(channelId).then(
        () => true,
        () => false,
      )
      onDone(channelId, isDefault, chosen, kind)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const submit = async () => {
    setError(null)
    const chosen = offered.filter((e) => events[e.value]).map((e) => e.value)
    if (!chosen.length) return setError('Pick at least one kind of change.')
    setBusy(true)
    try {
      const destination =
        picked && !isNew
          ? { id: picked, isDefault: picked === channels?.default_channel_id }
          : await createChannel()
      const watch = await api.watch(artifactId, destination.id, chosen)
      onDone(
        destination.id,
        destination.isDefault,
        chosen,
        watch.target_kind === 'url' ? 'url' : 'agent',
      )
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
              {plan?.kind !== 'none' && (
                <div>
                  <ButtonInline
                    aria-expanded={showAdvanced}
                    onClick={() => {
                      if (advanced) setEvents(startEvents())
                      setAdvanced((v) => !v)
                    }}
                  >
                    {showAdvanced ? 'Fewer options' : 'More options'}
                  </ButtonInline>
                </div>
              )}
            </>
          )}
          {showAdvanced && (
            <>
              <FormGroup>
                <Label htmlFor={ids.channel}>Where changes go</Label>
                <Select.Root value={picked ?? ''} disabled={!ready} onValueChange={setChannel}>
                  <Select.Trigger
                    id={ids.channel}
                    placeholder="Loading your channels…"
                    aria-describedby={target ? ids.target : undefined}
                  />
                  <Select.Content className="tw:max-w-[calc(100vw-1rem)]">
                    {ready &&
                      channelItems(known, channels.default_channel_id).map((item) => (
                        <Select.Item
                          key={item.value}
                          value={item.value}
                          title={item.label}
                          disabled={taken.has(item.value)}
                          hint={taken.has(item.value) ? TAKEN_HINT : undefined}
                        >
                          {item.label}
                        </Select.Item>
                      ))}
                  </Select.Content>
                </Select.Root>
                {target && (
                  <FormGroup.Help id={ids.target}>
                    <span className="tw:wrap-anywhere">{target}</span>
                  </FormGroup.Help>
                )}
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
                {offered.map((e) => (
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

          {takenError ? (
            <Alert
              variant="error"
              actions={
                <Button type="button" variant="secondary" size="small" onClick={retryTaken}>
                  Try again
                </Button>
              }
            >
              {watchErrorText(takenError, TAKEN_FAILED)}
            </Alert>
          ) : null}
          {error && <Alert variant="error">{error}</Alert>}
        </div>
      </Modal.Body>
      <Modal.Footer>
        <Button type="button" variant="invisible" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          variant="primary"
          disabled={busy}
          disabledReason={
            !ready
              ? takenError
                ? TAKEN_FAILED
                : 'Waiting for your channels to load.'
              : !showAdvanced && !plan
                ? 'Waiting for your channels to load.'
                : !showAdvanced && plan?.kind === 'watching'
                  ? alreadyWatching
                  : undefined
          }
          onClick={() => void (showAdvanced ? submit() : quickSubmit())}
        >
          {quick ? 'Follow' : 'Follow this artifact'}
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
  const dialogFocus = useDialogOpenerFocus()
  return (
    <Modal open={secret !== null} onOpenChange={onOpenChange}>
      <Modal.Content size="medium" data-agnes-spa-portal="" {...dialogFocus}>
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
