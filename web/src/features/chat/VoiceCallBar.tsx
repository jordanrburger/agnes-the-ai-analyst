import { Button } from '@keboola/design'
import { Mic, MicOff, PhoneOff } from '@keboola/design/icons'
import { AppLink } from '../../patterns/AppLink'
import { useNow } from './useNow'
import type { VoiceCall } from './useVoiceCall'
import { statusText, timerText, VOICE_COPY } from './voiceCopy'

export const VoiceCallBar = ({ voice }: { voice: VoiceCall }) => {
  const view = voice.view
  const now = useNow(view !== null && view.phase === 'on_call')
  if (!view) return null
  const mine = view.channel === 'browser'
  const live = mine && view.phase !== 'ended'
  const timer = timerText(view, now)
  const transcript = view.phase === 'ended' ? view.transcriptId : null
  return (
    <div
      role="region"
      aria-label={VOICE_COPY.region}
      data-phase={view.phase}
      className="tw:mx-auto tw:flex tw:w-full tw:max-w-4xl tw:flex-wrap tw:items-center tw:gap-3 tw:px-4 chat-gutter tw:pb-2"
    >
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
        <span className="tw:truncate tw:font-medium" title={view.name}>
          {view.name}
        </span>
        <span className="tw:text-sm tw:text-muted-foreground">
          <span role="status" aria-live="polite">
            {statusText(view)}
          </span>
          {timer && ` · ${timer}`}
        </span>
      </div>
      <div className="tw:flex tw:items-center tw:gap-2">
        {mine && view.phase === 'on_call' && (
          <Button
            variant="secondary"
            size="small"
            aria-pressed={view.muted}
            onClick={voice.toggleMute}
          >
            {view.muted ? <MicOff /> : <Mic />}
            {view.muted ? VOICE_COPY.unmute : VOICE_COPY.mute}
          </Button>
        )}
        {live && (
          <Button variant="danger" size="small" onClick={voice.hangup}>
            <PhoneOff />
            {VOICE_COPY.hangUp}
          </Button>
        )}
        {transcript && (
          <AppLink href={`/chat?session=${encodeURIComponent(transcript)}`}>
            {VOICE_COPY.transcript}
          </AppLink>
        )}
        {view.phase === 'ended' && (
          <Button variant="invisible" size="small" onClick={voice.dismiss}>
            {VOICE_COPY.close}
          </Button>
        )}
      </div>
    </div>
  )
}
