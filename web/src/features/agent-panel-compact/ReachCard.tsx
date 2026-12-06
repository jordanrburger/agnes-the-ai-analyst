import { Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { guardOn } from '../../bootstrap'
import { ConfirmAction } from '../../patterns'
import { SettingRow } from '../../patterns/SettingRow'
import { channelsApi, channelsHidden, turnOffWarning } from '../agent-settings/channels'
import { moreApi } from '../agent-settings/moreApi'
import { PanelCard } from './PanelCard'

export function ReachCard({ api, agentId }: { api: ApiClient; agentId: string }) {
  const queryClient = useQueryClient()
  const channels = useMemo(() => channelsApi(api), [api])
  const more = useMemo(() => moreApi(api), [api])
  const channelsKey = ['agent-builder', 'channels', agentId] as const
  const voiceKey = ['agent-panel', 'voice', agentId] as const
  const channelsOn = guardOn('chat_channels')
  const voiceOn = guardOn('voice_calls')
  const allowance = useQuery({
    queryKey: channelsKey,
    queryFn: () => channels.get(agentId),
    retry: false,
    enabled: channelsOn,
  })
  const voice = useQuery({
    queryKey: voiceKey,
    queryFn: () => more.voice(agentId),
    retry: false,
    enabled: voiceOn,
  })
  const [confirmOff, setConfirmOff] = useState(false)
  const setChannels = useMutation({
    mutationFn: (allowed: boolean) => channels.set(agentId, allowed),
    onSuccess: (fresh) => queryClient.setQueryData(channelsKey, fresh),
    meta: {
      success: (fresh: unknown) =>
        (fresh as { allowed: boolean }).allowed
          ? 'Team channels can now ask this agent.'
          : 'Team channels can no longer ask this agent.',
    },
  })
  const setVoice = useMutation({
    mutationFn: (enabled: boolean) => {
      const held = voice.data
      return more.saveVoice(agentId, {
        enabled,
        language_hint:
          held?.language_hint === 'cs' || held?.language_hint === 'en'
            ? held.language_hint
            : 'auto',
        require_pin: held?.require_pin,
        twilio_number: held?.twilio_number,
        voice_name: held?.voice_name,
      })
    },
    onSuccess: (fresh) => queryClient.setQueryData(voiceKey, fresh),
    meta: {
      success: (fresh: unknown) =>
        (fresh as { enabled: boolean }).enabled
          ? 'People can now call this agent.'
          : 'People can no longer call this agent.',
    },
  })
  const channelsShown =
    allowance.isSuccess || (allowance.isError && !channelsHidden(allowance.error))
  const voiceShown = voice.isSuccess
  if ((channelsOn && allowance.isPending) || (voiceOn && voice.isPending)) return null
  if (!channelsShown && !voiceShown) return null
  const parts = [
    'Web chat',
    ...(allowance.data?.allowed ? ['Team channels'] : []),
    ...(voice.data?.enabled ? ['Voice calls'] : []),
  ]
  return (
    <PanelCard card="reach" title="Where you reach it" summary={parts.join(' · ')}>
      <SettingRow
        label="Web chat"
        description="Always on, here and in the apps."
        control={({ controlId, descriptionId }) => (
          <Switch id={controlId} aria-describedby={descriptionId} checked disabled />
        )}
        disabled
      />
      {allowance.data ? (
        <SettingRow
          label="Team channels"
          description="Members of a team channel can ask it there."
          disabled={setChannels.isPending}
          control={({ controlId, descriptionId }) => (
            <Switch
              id={controlId}
              aria-describedby={descriptionId}
              checked={allowance.data.allowed}
              disabled={setChannels.isPending}
              onCheckedChange={(next) => {
                if (next !== true && allowance.data.channel_count > 0) setConfirmOff(true)
                else setChannels.mutate(next === true)
              }}
            />
          )}
        />
      ) : null}
      {voice.data ? (
        <SettingRow
          label="Voice calls"
          description={
            voice.data.enabled && voice.data.dial_string
              ? `People call it on ${voice.data.dial_string}.`
              : 'People can call it by phone.'
          }
          disabled={setVoice.isPending}
          control={({ controlId, descriptionId }) => (
            <Switch
              id={controlId}
              aria-describedby={descriptionId}
              checked={voice.data.enabled}
              disabled={setVoice.isPending}
              onCheckedChange={(next) => setVoice.mutate(next === true)}
            />
          )}
        />
      ) : null}
      <ConfirmAction
        open={confirmOff}
        title="Stop answering in team channels?"
        body={allowance.data ? turnOffWarning(allowance.data.channel_count) : ''}
        confirmLabel="Turn off"
        busy={setChannels.isPending}
        onCancel={() => setConfirmOff(false)}
        onConfirm={() => {
          setConfirmOff(false)
          setChannels.mutate(false)
        }}
      />
    </PanelCard>
  )
}
