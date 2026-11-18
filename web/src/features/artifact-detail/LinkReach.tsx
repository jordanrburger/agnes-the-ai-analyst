import type { ExtraSave } from '../share-dialog/ShareDialog'
import { AccessEndField } from './AccessEndField'
import { endErrorCode, endErrorMessage } from './accessEnds'
import { Button, Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { Calendar } from '@keboola/design/icons'
import { IconButton, Note, copyText } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi } from './api'
import {
  MIN_LINK_PASSWORD_LENGTH,
  isReach,
  passwordProblem,
  reachChoices,
  reachOf,
  serverMessage,
  type Reach,
} from './access'

export interface LinkReachProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
  onDirtyChange?: (dirty: boolean) => void
  register?: (entry: ExtraSave | null) => void
}

interface ReachEnds {
  everyone: string | null | undefined
  public: string | null | undefined
}

async function saveReach(
  client: ArtifactDetailApi,
  artifact: ArtifactDetail,
  reach: Reach,
  requirePassword: boolean,
  password: string,
  ends: ReachEnds,
) {
  const id = artifact.id
  const was = reachOf(artifact)
  const dropPassword = !requirePassword && Boolean(artifact.has_password)
  if (reach !== 'public') {
    await client.updateSettings(id, {
      instance_audience: reach === 'everyone' ? 'everyone' : 'shared',
      ...(reach === 'everyone' && ends.everyone !== undefined
        ? { everyone_ends_at: ends.everyone }
        : {}),
    })
    if (was === 'public') await client.setVisibility(id, 'instance')
    if (dropPassword) await client.clearPassword(id)
    return
  }
  const replacement = requirePassword ? password.trim() : ''
  if (was !== 'public' || replacement || ends.public !== undefined)
    await client.setVisibility(id, 'public', replacement || undefined, ends.public)
  if (dropPassword) await client.clearPassword(id)
}

export function LinkReach({
  client,
  artifact,
  brand,
  publicLinks,
  onDirtyChange,
  register,
}: LinkReachProps) {
  const queryClient = useQueryClient()
  const passwordId = useId()
  const reachId = useId()
  const saved = reachOf(artifact, publicLinks)
  const [reach, setReach] = useState<Reach>(saved)
  const [requirePassword, setRequirePassword] = useState(Boolean(artifact.has_password))
  const [password, setPassword] = useState('')
  const savedPublicEnd = artifact.public_link_ends_at ?? null
  const savedEveryoneEnd = artifact.everyone_ends_at ?? null
  const [publicEnd, setPublicEnd] = useState<string | null>(savedPublicEnd)
  const [everyoneEnd, setEveryoneEnd] = useState<string | null>(savedEveryoneEnd)
  const [dating, setDating] = useState(false)
  useEffect(() => setPublicEnd(savedPublicEnd), [savedPublicEnd])
  useEffect(() => setEveryoneEnd(savedEveryoneEnd), [savedEveryoneEnd])
  const ends: ReachEnds = {
    public: reach === 'public' && publicEnd !== savedPublicEnd ? publicEnd : undefined,
    everyone: reach === 'everyone' && everyoneEnd !== savedEveryoneEnd ? everyoneEnd : undefined,
  }
  const [problem, setProblem] = useState<string | null>(null)
  const [fieldProblem, setFieldProblem] = useState<string | null>(null)
  const edit =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value)
      setProblem(null)
      setFieldProblem(null)
    }
  const dirty =
    reach !== saved ||
    requirePassword !== Boolean(artifact.has_password) ||
    password.trim() !== '' ||
    ends.public !== undefined ||
    ends.everyone !== undefined
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  const save = useMutation({
    mutationFn: () => saveReach(client, artifact, reach, requirePassword, password, ends),
    onSuccess: async () => {
      if (!register) toast.success('Link access saved')
      setPassword('')
      await queryClient.invalidateQueries({ queryKey: KEYS.detail(artifact.id), exact: true })
    },
    onError: (error) => {
      const code = endErrorCode(error)
      setProblem(
        code
          ? `Could not save the access end date: ${endErrorMessage(code)}`
          : `Could not save who can open the link: ${serverMessage(error)}`,
      )
    },
  })
  const check = () => {
    if (!dirty) return true
    const refused = passwordProblem(
      reach,
      requirePassword,
      password,
      Boolean(artifact.has_password),
    )
    if (refused) {
      if (reach === 'public' && requirePassword) {
        setFieldProblem(refused)
        requestAnimationFrame(() => document.getElementById(passwordId)?.focus())
      } else setProblem(refused)
      return false
    }
    return true
  }
  const submit = async () => {
    if (!dirty) return true
    if (!check()) return false
    setProblem(null)
    return save.mutateAsync().then(
      () => true,
      () => false,
    )
  }
  const latest = useRef({ check, save: submit })
  latest.current = { check, save: submit }
  useEffect(() => {
    if (!register) return
    register({ check: () => latest.current.check(), save: () => latest.current.save() })
    return () => register(null)
  }, [register])
  const choices = reachChoices(brand, publicLinks)
  const chosen = choices.find((choice) => choice.value === reach)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Label
        htmlFor={reachId}
        className="tw:block tw:text-xs tw:font-semibold"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        General access
      </Label>
      {!publicLinks && artifact.visibility === 'public' && (
        <Note tone="warn">
          Public links are turned off here, so only people with access can open it.
        </Note>
      )}
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:items-center tw:gap-1 tw:self-start">
          <Select
            id={reachId}
            items={choices.map((choice) => ({ value: choice.value, label: choice.title }))}
            value={chosen?.value ?? 'private'}
            onValueChange={(value) => {
              if (!value || !isReach(value)) return
              setDating(false)
              edit(setReach)(value)
            }}
          />
          {!dating &&
            ((reach === 'public' && publicLinks && !publicEnd) ||
              (reach === 'everyone' && !everyoneEnd)) && (
              <IconButton
                label="Add an end date"
                variant="invisible"
                size="icon-sm"
                onClick={() => setDating(true)}
              >
                <Calendar aria-hidden size={16} />
              </IconButton>
            )}
        </div>
        {chosen && <p className="tw:m-0 tw:text-muted-foreground">{chosen.description}</p>}
        {reach === 'public' && saved === 'public' && artifact.url && (
          <div className="tw:self-start">
            <Button
              variant="secondary"
              size="small"
              onClick={() => void copyText(artifact.url ?? '', { copied: 'Link copied' })}
            >
              Copy link
            </Button>
          </div>
        )}
      </div>
      {reach === 'public' && publicLinks && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <Checkbox
            checked={requirePassword}
            onCheckedChange={edit((checked: boolean) => setRequirePassword(checked))}
          >
            Require a password
          </Checkbox>
          {requirePassword && (
            <FormGroup>
              <Label htmlFor={passwordId}>Password</Label>
              <TextInput
                id={passwordId}
                type="password"
                autoComplete="new-password"
                value={password}
                placeholder={
                  artifact.has_password
                    ? 'Password is set; type a new one to change it'
                    : `Enter at least ${MIN_LINK_PASSWORD_LENGTH} characters`
                }
                onValueChange={edit(setPassword)}
                aria-invalid={fieldProblem ? true : undefined}
              />
              {fieldProblem && <FormGroup.Error role="alert">{fieldProblem}</FormGroup.Error>}
              <FormGroup.Help>You and Editors open it without the password.</FormGroup.Help>
            </FormGroup>
          )}
          <AccessEndField
            target="the public link"
            endsAt={publicEnd}
            open={dating}
            onOpenChange={setDating}
            onChange={edit(setPublicEnd)}
          />
        </div>
      )}
      {reach === 'everyone' && (
        <AccessEndField
          target="everyone signed in"
          endsAt={everyoneEnd}
          open={dating}
          onOpenChange={setDating}
          onChange={edit(setEveryoneEnd)}
        />
      )}
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {dirty && !register && (
        <div>
          <Button size="small" disabled={save.isPending} onClick={() => void submit()}>
            {save.isPending ? 'Saving…' : 'Save link access'}
          </Button>
        </div>
      )}
    </div>
  )
}
