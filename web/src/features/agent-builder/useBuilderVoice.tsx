import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { useVoiceCall } from '../chat/useVoiceCall'
import { useVoiceFrames } from '../chat/useVoiceFrames'
import { VoiceCallBar } from '../chat/VoiceCallBar'

export function useBuilderVoice(api: ApiClient, enabled: boolean): ReactNode {
  const voiceCall = useVoiceCall(api, enabled, enabled)
  useVoiceFrames(api, enabled, voiceCall.onPresence)
  return <VoiceCallBar voice={voiceCall} />
}
