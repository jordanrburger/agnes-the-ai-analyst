import { Button, Label, RadioGroup } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { DialogShell } from '../../patterns/DialogShell'
import { gelSupported } from '../../patterns/gel/engine'
import { toast } from '../../patterns/toast'
import { useBrand } from '../../brand'
import {
  GLASS_COLORS,
  GLASS_SHAPES,
  GLASS_SHAPE_LABEL,
  GLASS_TONE,
  type GlassColour,
  type GlassShape,
  type GlassLook,
  glassEnabled,
  looksEditable,
  lookFor,
  pickLook,
} from '../../patterns/glass/glassLooks'
import type { AgentsListApi } from './api'
import { agentDisplayName, type AgentIndexRow } from './model'

export interface AgentLookDialogProps {
  agentId: string
  name: string
  current: GlassLook
  chosenByOwner: boolean
  busy: boolean
  error?: string
  onCancel: () => void
  onSave: (change: Partial<GlassLook>) => void
  onAuto: () => void
}

function Tiles<T extends string>({
  label,
  labelId,
  options,
  value,
  onChange,
  render,
  name,
}: {
  label: string
  labelId: string
  options: readonly T[]
  value: T
  onChange: (value: T) => void
  render: (option: T) => ReactNode
  name: (option: T) => string
}) {
  return (
    <div className="agent-look__group">
      <Label id={labelId}>{label}</Label>
      <RadioGroup<T>
        variant="radio"
        orientation="horizontal"
        aria-labelledby={labelId}
        value={value}
        onValueChange={onChange}
        className="agent-look__tiles"
      >
        {options.map((option) => (
          <RadioGroup.Item key={option} value={option}>
            <span className="agent-look__tile" data-agent-avatar-hover>
              {render(option)}
              <span className="agent-look__name">{name(option)}</span>
            </span>
          </RadioGroup.Item>
        ))}
      </RadioGroup>
    </div>
  )
}

export function AgentLookDialog({
  agentId,
  name,
  current,
  chosenByOwner,
  busy,
  error,
  onCancel,
  onSave,
  onAuto,
}: AgentLookDialogProps) {
  const brand = useBrand()
  const base = useId()
  const [look, setLook] = useState<GlassLook>(current)
  const dirty = look.colour !== current.colour || look.shape !== current.shape
  useEffect(() => {
    const frames = [...document.querySelectorAll('iframe')]
    frames.forEach((frame) => frame.setAttribute('inert', ''))
    let tries = 0
    const focus = window.setInterval(() => {
      const radio = document.querySelector<HTMLElement>(
        '.agent-look [role="radio"][aria-checked="true"]',
      )
      tries += 1
      const inside = document.activeElement?.closest('[role="dialog"]')
      if (radio && !inside) radio.focus()
      if (tries > 20) window.clearInterval(focus)
    }, 50)
    return () => {
      window.clearInterval(focus)
      frames.forEach((frame) => frame.removeAttribute('inert'))
    }
  }, [])
  return (
    <DialogShell
      open
      size="large"
      title={`Choose how ${name} looks`}
      body={
        chosenByOwner
          ? 'You picked this look.'
          : `${brand.full} picked a look none of your other agents use, so each one is easy to tell apart.`
      }
      onDismiss={onCancel}
      error={error}
      actions={
        <>
          {chosenByOwner ? (
            <Button variant="secondary" onClick={onAuto} disabled={busy}>
              Let {brand.full} choose
            </Button>
          ) : null}
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSave({ colour: look.colour, shape: look.shape })}
            disabled={busy}
            disabledReason={dirty ? undefined : 'Pick a different colour or shape first.'}
          >
            Save look
          </Button>
        </>
      }
    >
      <div className="agent-look">
        <div className="agent-look__preview">
          <AgentAvatar seed={agentId} look={look} size={112} awake glow />
          <span className="agent-look__caption">
            {GLASS_TONE[look.colour].label} {GLASS_SHAPE_LABEL[look.shape].toLowerCase()}
          </span>
        </div>
        <div className="agent-look__choices">
          {gelSupported() ? (
            <Tiles<GlassShape>
              label="Shape"
              labelId={`${base}-shape`}
              options={GLASS_SHAPES}
              value={look.shape}
              onChange={(shape) => setLook((l) => ({ ...l, shape }))}
              name={(option) => GLASS_SHAPE_LABEL[option]}
              render={(shape) => (
                <AgentAvatar
                  seed={agentId}
                  look={{ colour: look.colour, accessory: 'none', shape }}
                  size={32}
                  flat
                />
              )}
            />
          ) : null}
          <Tiles<GlassColour>
            label="Colour"
            labelId={`${base}-colour`}
            options={GLASS_COLORS}
            value={look.colour}
            onChange={(colour) => setLook((l) => ({ ...l, colour }))}
            name={(c) => GLASS_TONE[c].label}
            render={(colour) => (
              <AgentAvatar
                seed={agentId}
                look={{ colour, accessory: 'none', shape: look.shape }}
                size={32}
                flat
              />
            )}
          />
        </div>
      </div>
    </DialogShell>
  )
}

export const canChangeLook = (agent: AgentIndexRow) =>
  glassEnabled() && looksEditable() && !agent.is_default && agent.editable

export function useAgentLook(client: AgentsListApi, brand: string) {
  const queryClient = useQueryClient()
  const [target, setTarget] = useState<AgentIndexRow | null>(null)
  const fullBrand = useBrand().full
  const name = target ? agentDisplayName(target, brand) : ''
  const done = (
    look: { colour: string; accessory: string; shape?: string | null },
    words: string,
  ) => {
    if (target) pickLook(target.id, lookFor('', look))
    void queryClient.invalidateQueries()
    setTarget(null)
    toast(words, 'success')
  }
  const save = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (change: Partial<GlassLook>) => client.setLook(target?.id ?? '', change),
    onSuccess: (look) => done(look, `Saved how ${name} looks.`),
  })
  const auto = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.resetLook(target?.id ?? ''),
    onSuccess: (look) => done(look, `${fullBrand} picked a look for ${name}.`),
  })
  const openLook = (agent: AgentIndexRow) => {
    window.focus()
    save.reset()
    auto.reset()
    setTarget(agent)
  }
  const lookDialog = target ? (
    <AgentLookDialog
      key={target.id}
      agentId={target.id}
      name={name}
      current={lookFor(target.id, target.avatar)}
      chosenByOwner={target.avatar?.source === 'owner'}
      busy={save.isPending || auto.isPending}
      error={(save.error ?? auto.error)?.message}
      onCancel={() => setTarget(null)}
      onSave={(change) => save.mutate(change)}
      onAuto={() => auto.mutate()}
    />
  ) : null
  return { openLook, lookDialog }
}
