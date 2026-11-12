import type { ExtraSave } from '../share-dialog/ShareDialog'
import { AccessEndField } from './AccessEndField'
import { endErrorCode, endErrorMessage } from './accessEnds'
import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import { ChoiceList, Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi } from './api'
import {
  MIN_LINK_PASSWORD_LENGTH,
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
  const [reach, setReach] = useState<Reach>(() => reachOf(artifact))
  const [requirePassword, setRequirePassword] = useState(Boolean(artifact.has_password))
  const [password, setPassword] = useState('')
  const savedPublicEnd = artifact.public_link_ends_at ?? null
  const savedEveryoneEnd = artifact.everyone_ends_at ?? null
  const [publicEnd, setPublicEnd] = useState<string | null>(savedPublicEnd)
  const [everyoneEnd, setEveryoneEnd] = useState<string | null>(savedEveryoneEnd)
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
    reach !== reachOf(artifact) ||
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
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:font-semibold">Who can open the link</p>
      {!publicLinks && artifact.visibility === 'public' && (
        <Note tone="warn">
          Public link turned off on this instance — only signed-in people it is shared with can open
          it. Pick another option to change who can open it.
        </Note>
      )}
      <ChoiceList
        label="Who can open the link"
        describe="always"
        value={reach}
        onChange={edit(setReach)}
        items={reachChoices(brand, publicLinks).map((choice) => ({
          ...choice,
          detail:
            choice.value === 'public' ? (
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Checkbox
                  checked={requirePassword}
                  description="Anyone opening the public link enters it first; you and Editors skip it."
                  onCheckedChange={edit((checked: boolean) => setRequirePassword(checked))}
                >
                  Require a password to open the link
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
                  </FormGroup>
                )}
                <AccessEndField
                  target="the public link"
                  endsAt={publicEnd}
                  onChange={edit(setPublicEnd)}
                />
              </div>
            ) : choice.value === 'everyone' ? (
              <AccessEndField
                target="everyone signed in"
                endsAt={everyoneEnd}
                onChange={edit(setEveryoneEnd)}
              />
            ) : undefined,
        }))}
      />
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
