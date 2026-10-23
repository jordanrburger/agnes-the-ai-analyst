import { useCallback, useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import {
  isTerminalState,
  startBrowserCall,
  type BrowserCall,
  type BrowserCallView,
} from './voiceCall'
import { VOICE_COPY } from './voiceCopy'
import {
  endedPhoneView,
  isEndFrame,
  lateEndedView,
  phoneViewFrom,
  presenceEndText,
  type CurrentCall,
  type PhoneCallView,
  type PresenceFrame,
  type VoiceView,
} from './voicePresence'

export const VOICE_WORKLET_URL = '/static/js/voice_worklet.js'
const ENDED_HIDE_MS = 8000
const PHONE_POLL_MS = 10000

export interface VoiceCall {
  view: VoiceView | null
  available: boolean
  start: (slug: string, name: string, chatSessionId: string | null) => void
  hangup: () => void
  toggleMute: () => void
  dismiss: () => void
  onPresence: (frame: PresenceFrame) => void
}

export const useVoiceCall = (api: ApiClient, ready: boolean, enabled: boolean): VoiceCall => {
  const [browser, setBrowser] = useState<BrowserCallView | null>(null)
  const [phone, setPhone] = useState<PhoneCallView | null>(null)
  const [blocked, setBlocked] = useState(false)
  const callRef = useRef<BrowserCall | null>(null)
  const browserRef = useRef<BrowserCallView | null>(null)
  const phoneRef = useRef<PhoneCallView | null>(null)
  const restoring = useRef(false)
  const pendingEnd = useRef<PresenceFrame | null>(null)

  const commitBrowser = useCallback((next: BrowserCallView | null) => {
    browserRef.current = next
    setBrowser(next)
  }, [])

  const commitPhone = useCallback((next: PhoneCallView | null) => {
    phoneRef.current = next
    setPhone(next)
  }, [])

  const current = useCallback((): VoiceView | null => browserRef.current ?? phoneRef.current, [])

  const fetchCurrent = useCallback(async (): Promise<CurrentCall | null | undefined> => {
    try {
      const { data, response } = await api.GET('/api/v1/voice/calls/current')
      return response.ok ? (data ?? null) : undefined
    } catch {
      return undefined
    }
  }, [api])

  const showPresence = useCallback(
    (call: CurrentCall) => {
      if (call.channel === 'browser') return
      if (browserRef.current && browserRef.current.phase !== 'ended') return
      if (isTerminalState(call.state)) return
      commitBrowser(null)
      callRef.current = null
      commitPhone(phoneViewFrom(call, phoneRef.current, Date.now()))
    },
    [commitBrowser, commitPhone],
  )

  const endPhone = useCallback(
    (message: string) => {
      const view = phoneRef.current
      if (!view || view.phase === 'ended') return
      commitPhone(endedPhoneView(view, message, Date.now()))
    },
    [commitPhone],
  )

  const attachTranscript = useCallback(
    (frame: PresenceFrame) => {
      if (!frame.chatSessionId || !isTerminalState(frame.state)) return
      const chatId = frame.chatSessionId
      const view = current()
      if (!view || view.callId !== frame.callId) return
      if (view.channel === 'browser') callRef.current?.attachTranscript(chatId)
      else commitPhone({ ...view, transcriptId: chatId })
    },
    [commitPhone, current],
  )

  const onPresence = useCallback(
    (frame: PresenceFrame) => {
      const view = current()
      if (
        restoring.current &&
        isEndFrame(frame) &&
        frame.channel !== 'browser' &&
        (!view || view.callId !== frame.callId)
      ) {
        pendingEnd.current = frame
        return
      }
      attachTranscript(frame)
      if (frame.channel === 'browser') {
        if (callRef.current && callRef.current.callId() === frame.callId && isEndFrame(frame)) {
          callRef.current.finishFromPresence(presenceEndText(frame))
        }
        return
      }
      const phoneView = phoneRef.current
      if (isEndFrame(frame)) {
        if (phoneView && phoneView.callId === frame.callId) endPhone(presenceEndText(frame))
        return
      }
      if (phoneView && phoneView.callId === frame.callId) {
        showPresence({
          call_id: frame.callId,
          channel: frame.channel ?? 'phone',
          state: frame.state ?? '',
          connected_at: frame.connectedAt,
          agent_slug: frame.agentSlug,
        })
        return
      }
      void fetchCurrent().then((call) => {
        if (call && call.call_id === frame.callId) showPresence(call)
      })
    },
    [attachTranscript, current, endPhone, fetchCurrent, showPresence],
  )

  useEffect(() => {
    if (!enabled) return
    restoring.current = true
    pendingEnd.current = null
    let alive = true
    void fetchCurrent().then((call) => {
      if (!alive) return
      restoring.current = false
      if (call) showPresence(call)
      const frame = pendingEnd.current
      pendingEnd.current = null
      if (!frame) return
      const view = current()
      if (view && view.callId === frame.callId) {
        onPresence(frame)
        return
      }
      if (view) return
      const late = lateEndedView(frame)
      if (late) commitPhone(late)
    })
    return () => {
      alive = false
      restoring.current = false
    }
  }, [enabled, current, fetchCurrent, showPresence, onPresence, commitPhone])

  const phoning = phone !== null && phone.phase !== 'ended'
  useEffect(() => {
    if (!phoning) return
    const timer = window.setInterval(() => {
      const view = phoneRef.current
      if (!view || view.phase === 'ended') return
      void fetchCurrent().then((call) => {
        const latest = phoneRef.current
        if (call === undefined || !latest || latest.phase === 'ended') return
        if (!call || call.call_id !== latest.callId) endPhone(VOICE_COPY.ended)
        else showPresence(call)
      })
    }, PHONE_POLL_MS)
    return () => window.clearInterval(timer)
  }, [phoning, fetchCurrent, endPhone, showPresence])

  const shown: VoiceView | null = browser ?? phone

  const dismiss = useCallback(() => {
    if (browserRef.current?.phase === 'ended') {
      callRef.current = null
      commitBrowser(null)
    }
    if (phoneRef.current?.phase === 'ended') commitPhone(null)
  }, [commitBrowser, commitPhone])

  const lingering = shown !== null && shown.phase === 'ended' && shown.transcriptId === null
  useEffect(() => {
    if (!lingering) return
    const timer = window.setTimeout(dismiss, ENDED_HIDE_MS)
    return () => window.clearTimeout(timer)
  }, [lingering, dismiss])

  useEffect(() => {
    const onHide = () => callRef.current?.pageHide()
    window.addEventListener('pagehide', onHide)
    return () => {
      window.removeEventListener('pagehide', onHide)
      callRef.current?.hangup()
    }
  }, [])

  const start = useCallback(
    (slug: string, name: string, chatSessionId: string | null) => {
      if (browserRef.current && browserRef.current.phase !== 'ended') {
        toast.error(VOICE_COPY.alreadyOnCall)
        return
      }
      if (phoneRef.current && phoneRef.current.phase !== 'ended') {
        toast.error(VOICE_COPY.alreadyOnPhone)
        return
      }
      commitPhone(null)
      const call = startBrowserCall({
        api,
        slug,
        name,
        chatSessionId,
        workletUrl: VOICE_WORKLET_URL,
        onChange: (view) => {
          if (callRef.current === call || callRef.current === null) commitBrowser(view)
        },
        onNotConfigured: () => setBlocked(true),
      })
      callRef.current = call
      commitBrowser(call.view())
    },
    [api, commitBrowser, commitPhone],
  )

  const hangup = useCallback(() => callRef.current?.hangup(), [])
  const toggleMute = useCallback(() => callRef.current?.toggleMute(), [])

  return {
    view: shown,
    available: ready && !blocked,
    start,
    hangup,
    toggleMute,
    dismiss,
    onPresence,
  }
}
