import type { ApiClient } from '../../api/client'
import {
  closeText,
  endText,
  messageFor,
  VOICE_COPY,
  VOICE_MESSAGES,
  type VoiceError,
  type VoicePhase,
} from './voiceCopy'

const CAPTURE_RATE = 16000
const PLAYBACK_RATE = 24000
const MAX_UP_BYTES = 32 * 1024
const MAX_BUFFERED_BYTES = 256 * 1024
const PLAYBACK_LEAD_S = 0.05
const RING_HZ = 425
const RING_ON_S = 1
const RING_CYCLE_S = 4
const RING_CYCLES = 15
const RING_GAIN = 0.08
const RING_RAMP_S = 0.02
const TERMINAL_STATES: ReadonlySet<string> = new Set(['ended', 'failed', 'rejected'])

export const isTerminalState = (state: string | null | undefined) =>
  state !== null && state !== undefined && TERMINAL_STATES.has(state)

export interface BrowserCallView {
  phase: VoicePhase
  channel: 'browser'
  name: string
  callId: string | null
  connectedAt: number | null
  duration: number | null
  endText: string | null
  muted: boolean
  transcriptId: string | null
}

export interface BrowserCallDeps {
  api: ApiClient
  slug: string
  name: string
  chatSessionId: string | null
  workletUrl: string
  onChange: (view: BrowserCallView) => void
  onNotConfigured: () => void
}

export interface BrowserCall {
  view: () => BrowserCallView
  callId: () => string | null
  hangup: () => void
  toggleMute: () => void
  finishFromPresence: (text: string) => void
  attachTranscript: (chatId: string) => void
  pageHide: () => void
}

interface PlayingChunk {
  src: AudioBufferSourceNode
  mark: number
  flushed: boolean
}

interface Ring {
  osc: OscillatorNode
  gain: GainNode
}

interface Failure extends VoiceError {
  status?: number
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

const failureFrom = (status: number, body: unknown): Failure => {
  const record = isRecord(body) ? body : {}
  const detail = isRecord(record.detail) ? record.detail : null
  const raw = detail?.error ?? detail?.code ?? record.error
  let code = typeof raw === 'string' ? raw : ''
  if (!code && status === 501) code = 'requires_postgres_backend'
  const message = detail?.message
  return { code, status, serverMessage: typeof message === 'string' ? message : '' }
}

const errorFields = (error: unknown): Failure => {
  if (!isRecord(error)) return {}
  const code = error.code
  const name = error.name
  const serverMessage = error.serverMessage
  return {
    code: typeof code === 'string' ? code : undefined,
    name: typeof name === 'string' ? name : undefined,
    serverMessage: typeof serverMessage === 'string' ? serverMessage : undefined,
  }
}

export const voiceSupported = () =>
  typeof AudioContext !== 'undefined' &&
  typeof AudioWorkletNode !== 'undefined' &&
  typeof WebSocket !== 'undefined' &&
  Boolean(navigator.mediaDevices?.getUserMedia)

const socketUrl = (slug: string) => {
  const proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://'
  return `${proto}${window.location.host}/api/v1/agents/${encodeURIComponent(slug)}/voice`
}

const authFrame = (ticket: string) => JSON.stringify({ type: 'auth', ticket })

const hangUpOpenSocket = (ws: WebSocket) => {
  try {
    ws.send(JSON.stringify({ type: 'hangup' }))
    ws.close(1000)
  } catch {
    return
  }
}

const abandon = (slug: string, ticket: string) => {
  let ws: WebSocket
  try {
    ws = new WebSocket(socketUrl(slug))
  } catch {
    return
  }
  ws.onopen = () => {
    try {
      ws.send(authFrame(ticket))
    } catch {
      return
    } finally {
      hangUpOpenSocket(ws)
    }
  }
}

const parseFrame = (data: string): Record<string, unknown> | null => {
  try {
    const frame: unknown = JSON.parse(data)
    return isRecord(frame) ? frame : null
  } catch {
    return null
  }
}

const text = (value: unknown) => (typeof value === 'string' ? value : null)

export const startBrowserCall = (deps: BrowserCallDeps): BrowserCall => {
  let view: BrowserCallView = {
    phase: 'ringing',
    channel: 'browser',
    name: deps.name,
    callId: null,
    connectedAt: null,
    duration: null,
    endText: null,
    muted: false,
    transcriptId: null,
  }
  let ctx: AudioContext | null = null
  let ws: WebSocket | null = null
  let stream: MediaStream | null = null
  let source: MediaStreamAudioSourceNode | null = null
  let capture: AudioWorkletNode | null = null
  let sink: GainNode | null = null
  let ring: Ring | null = null
  let playing: PlayingChunk[] = []
  let playhead = 0

  const ended = () => view.phase === 'ended'

  const emit = (patch: Partial<BrowserCallView>) => {
    view = { ...view, ...patch }
    deps.onChange(view)
  }

  const socketOpen = () => ws !== null && ws.readyState === WebSocket.OPEN

  const sendJson = (frame: Record<string, unknown>) => {
    if (ws && socketOpen()) ws.send(JSON.stringify(frame))
  }

  const startRing = () => {
    if (!ctx) return
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.frequency.value = RING_HZ
    gain.gain.value = 0
    osc.connect(gain)
    gain.connect(ctx.destination)
    const t0 = ctx.currentTime + PLAYBACK_LEAD_S
    for (let i = 0; i < RING_CYCLES; i += 1) {
      const s = t0 + i * RING_CYCLE_S
      gain.gain.setValueAtTime(0, s)
      gain.gain.linearRampToValueAtTime(RING_GAIN, s + RING_RAMP_S)
      gain.gain.setValueAtTime(RING_GAIN, s + RING_ON_S - RING_RAMP_S)
      gain.gain.linearRampToValueAtTime(0, s + RING_ON_S)
    }
    osc.start(t0)
    osc.stop(t0 + RING_CYCLES * RING_CYCLE_S)
    ring = { osc, gain }
  }

  const stopRing = () => {
    if (!ring) return
    const current = ring
    ring = null
    const quiet = (step: () => void) => {
      try {
        step()
      } catch {
        return
      }
    }
    quiet(() => {
      current.gain.gain.cancelScheduledValues(0)
      current.gain.gain.value = 0
      current.osc.stop()
    })
    quiet(() => {
      current.osc.disconnect()
      current.gain.disconnect()
    })
  }

  const flushPlayback = () => {
    const chunks = playing
    playing = []
    for (const chunk of chunks) {
      chunk.flushed = true
      try {
        chunk.src.stop()
      } catch {
        return
      }
      try {
        chunk.src.disconnect()
      } catch {
        return
      }
    }
    playhead = ctx ? ctx.currentTime : 0
  }

  const teardownAudio = () => {
    stopRing()
    if (ctx) flushPlayback()
    if (capture) capture.port.onmessage = null
    for (const node of [source, capture, sink]) {
      try {
        node?.disconnect()
      } catch {
        return
      }
    }
    stream?.getTracks().forEach((track) => track.stop())
    if (ctx && ctx.state !== 'closed') ctx.close().catch(() => undefined)
    source = null
    capture = null
    sink = null
  }

  const finish = (message: string, options: { hangup?: boolean; notConfigured?: boolean } = {}) => {
    if (ended()) return
    const duration = view.connectedAt ? Date.now() - view.connectedAt : null
    view = { ...view, phase: 'ended', endText: message, duration }
    teardownAudio()
    if (options.hangup) sendJson({ type: 'hangup' })
    if (ws && ws.readyState <= WebSocket.OPEN) {
      try {
        ws.close(1000)
      } catch {
        return
      }
    }
    if (options.notConfigured) deps.onNotConfigured()
    deps.onChange(view)
  }

  const ack = (mark: number) => {
    if (!ended()) sendJson({ type: 'ack', mark })
  }

  const sendAudio = (buf: unknown) => {
    if (view.phase !== 'on_call' || !ws || !socketOpen()) return
    if (!(buf instanceof ArrayBuffer) || buf.byteLength === 0) return
    if (ws.bufferedAmount > MAX_BUFFERED_BYTES) return
    ws.send(buf.byteLength > MAX_UP_BYTES ? buf.slice(0, MAX_UP_BYTES) : buf)
  }

  const startCapture = () => {
    if (!ctx || !stream) return
    source = ctx.createMediaStreamSource(stream)
    capture = new AudioWorkletNode(ctx, 'agnes-voice-capture', {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [1],
      channelCount: 1,
      channelCountMode: 'explicit',
      processorOptions: { targetRate: CAPTURE_RATE },
    })
    sink = ctx.createGain()
    sink.gain.value = 0
    capture.port.onmessage = (event: MessageEvent) => sendAudio(event.data)
    source.connect(capture)
    capture.connect(sink)
    sink.connect(ctx.destination)
  }

  const playChunk = (data: ArrayBuffer) => {
    if (!ctx || data.byteLength < 4 || ended()) return
    const mark = new DataView(data).getUint32(0, false)
    const samples = (data.byteLength - 4) >> 1
    if (!samples) {
      ack(mark)
      return
    }
    const pcm = new Int16Array(data, 4, samples)
    const buffer = ctx.createBuffer(1, samples, PLAYBACK_RATE)
    const out = buffer.getChannelData(0)
    for (let i = 0; i < samples; i += 1) out[i] = (pcm[i] ?? 0) / 32768
    const src = ctx.createBufferSource()
    src.buffer = buffer
    src.connect(ctx.destination)
    const at = Math.max(ctx.currentTime + PLAYBACK_LEAD_S, playhead)
    const entry: PlayingChunk = { src, mark, flushed: false }
    src.onended = () => {
      playing = playing.filter((chunk) => chunk !== entry)
      if (!entry.flushed) ack(mark)
    }
    playing.push(entry)
    src.start(at)
    playhead = at + buffer.duration
  }

  const pickUp = () => {
    if (view.phase !== 'ringing') return
    stopRing()
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => undefined)
    emit({ phase: 'on_call', connectedAt: Date.now() })
  }

  const onFrame = (frame: Record<string, unknown>) => {
    if (frame.type === 'state') {
      const state = text(frame.state) ?? text(frame.value)
      if (state === 'connected') pickUp()
      else if (isTerminalState(state)) {
        finish(endText(state, text(frame.reason) ?? text(frame.end_reason)))
      }
    } else if (frame.type === 'flush') {
      flushPlayback()
    } else if (frame.type === 'error') {
      const code = text(frame.error) ?? text(frame.code) ?? undefined
      finish(messageFor({ code, serverMessage: text(frame.message) ?? undefined }), {
        notConfigured: code === 'voice_not_configured',
      })
    }
  }

  const openSocket = (ticket: string) => {
    const socket = new WebSocket(socketUrl(deps.slug))
    socket.binaryType = 'arraybuffer'
    ws = socket
    socket.onopen = () => {
      try {
        socket.send(authFrame(ticket))
      } catch {
        return
      }
      if (ended()) {
        hangUpOpenSocket(socket)
        return
      }
      try {
        startCapture()
      } catch {
        finish(VOICE_MESSAGES.audio_unsupported, { hangup: true })
      }
    }
    socket.onmessage = (event: MessageEvent) => {
      if (typeof event.data === 'string') {
        const frame = parseFrame(event.data)
        if (frame) onFrame(frame)
      } else if (event.data instanceof ArrayBuffer) {
        playChunk(event.data)
      }
    }
    socket.onclose = (event: CloseEvent) => {
      if (ws !== socket && ws !== null) return
      ws = null
      if (ended()) return
      finish(closeText(event.code, view.phase))
    }
  }

  const requestTicket = async () => {
    const { data, error, response } = await deps.api.POST('/api/v1/agents/{slug}/voice/ticket', {
      params: { path: { slug: deps.slug } },
      body: { lang: navigator.language || null, chat_session_id: deps.chatSessionId },
    })
    if (!response.ok) throw failureFrom(response.status, error)
    if (!data || !data.ticket) throw failureFrom(response.status, null)
    return data
  }

  const run = async () => {
    const media = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      video: false,
    })
    stream = media
    if (ended() || !ctx) {
      media.getTracks().forEach((track) => track.stop())
      return
    }
    await ctx.audioWorklet.addModule(deps.workletUrl)
    if (ended()) return
    const ticket = await requestTicket()
    if (ended()) {
      abandon(deps.slug, ticket.ticket)
      return
    }
    emit({ callId: ticket.call_id || null, name: ticket.agent.name || view.name })
    openSocket(ticket.ticket)
  }

  if (!voiceSupported()) {
    view = { ...view, phase: 'ended', endText: VOICE_MESSAGES.audio_unsupported }
    queueMicrotask(() => deps.onChange(view))
  } else {
    try {
      ctx = new AudioContext({ latencyHint: 'interactive' })
    } catch {
      view = { ...view, phase: 'ended', endText: VOICE_MESSAGES.audio_unsupported }
      queueMicrotask(() => deps.onChange(view))
    }
    if (ctx) {
      if (ctx.state === 'suspended') ctx.resume().catch(() => undefined)
      startRing()
      queueMicrotask(() => deps.onChange(view))
      run().catch((error: unknown) => {
        if (ended()) return
        const fields = errorFields(error)
        finish(messageFor(fields), { notConfigured: fields.code === 'voice_not_configured' })
      })
    }
  }

  return {
    view: () => view,
    callId: () => view.callId,
    hangup: () => finish(VOICE_COPY.ended, { hangup: true }),
    toggleMute: () => {
      if (view.phase !== 'on_call' || !stream) return
      const muted = !view.muted
      stream.getAudioTracks().forEach((track) => {
        track.enabled = !muted
      })
      emit({ muted })
    },
    finishFromPresence: (message) => finish(message),
    attachTranscript: (chatId) => emit({ transcriptId: chatId }),
    pageHide: () => {
      if (ended()) return
      sendJson({ type: 'hangup' })
      try {
        ws?.close(1000)
      } catch {
        return
      }
    },
  }
}
