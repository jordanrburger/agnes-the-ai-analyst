import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import {
  contributeSkillApi,
  loadContributeSkillPage,
  skillFromClipboard,
  type ContributedSkill,
  type ContributeSkillPage,
} from '../../features/contribute-skill/api'
import { Note, StateView } from '../../patterns'
import {
  FormPage,
  type DangerAction,
  type FormSection,
  type FormValues,
} from '../../patterns/FormPage'

const PLACEHOLDER = '---\nname: my-skill\ndescription: ...\n---\n\n# My skill ...'

export const Route = createFileRoute('/admin/contribute-skill')({
  component: ContributeSkillRoute,
})

function ContributeSkillRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const brand = bootstrap.instance.brand || 'Agnes'
  const client = useMemo(() => contributeSkillApi(api), [api])
  const { toasts, toast } = useToasts()
  const [published, setPublished] = useState<ContributedSkill | null>(null)
  const [baseline, setBaseline] = useState<FormValues | null>(null)
  const page = useQuery({
    queryKey: ['contribute-skill'],
    queryFn: () => loadContributeSkillPage(client),
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
  })

  const source = (data: ContributeSkillPage): FormSection => ({
    id: 'skill-source',
    title: 'Skill source',
    description: (
      <>
        The full <code>SKILL.md</code>, including the <code>--- name: … ---</code> frontmatter.{' '}
        {brand} derives the plugin from the skill&rsquo;s <code>name:</code>.
      </>
    ),
    fields: [
      {
        kind: 'select',
        name: 'grant_group',
        label: 'Visible to',
        required: true,
        options: data.groups.map((name) => ({ value: name, label: name })),
      },
      {
        kind: 'multiline',
        name: 'skill_md',
        label: 'SKILL.md',
        required: true,
        placeholder: PLACEHOLDER,
        minRows: 17,
        action: {
          label: 'Paste from clipboard',
          run: async () => {
            const clipboard = await skillFromClipboard()
            if (!clipboard.blocked) return clipboard.text.trim() ? clipboard.text : null
            toast('Clipboard blocked — paste the skill manually (⌘V / Ctrl+V).', 'warning')
            return null
          },
        },
      },
    ],
    values: baseline ?? {
      grant_group: data.groups.includes('Admin') ? 'Admin' : (data.groups[0] ?? ''),
      skill_md: data.prefill,
    },
    submitLabel: `Publish to ${brand}`,
    onSubmit: async (values) => {
      const result = await client.publish(String(values.skill_md ?? ''), String(values.grant_group))
      setBaseline(values)
      setPublished(result)
      toast(`Published “${result.skill_name}”.`, 'success')
    },
  })

  const removal = (skill: ContributedSkill): DangerAction => ({
    id: 'remove-skill',
    title: 'Remove this skill',
    description: `Deletes “${skill.skill_name}” from the Agnes Contributed collection and revokes its group grant.`,
    actionLabel: 'Remove this skill',
    confirmTitle: `Remove “${skill.skill_name}”?`,
    confirmLabel: 'Remove',
    busyLabel: 'Removing…',
    onConfirm: async () => {
      await client.remove(skill.plugin_name)
      setBaseline((prev) => (prev ? { ...prev, skill_md: '' } : prev))
      setPublished(null)
      toast(`Removed “${skill.skill_name}”.`, 'success')
    },
  })

  return (
    <FormPage
      query={page}
      header={() => ({
        eyebrow: 'Administration · Marketplace',
        title: 'Contribute a skill',
        subtitle: (
          <>
            Paste a generated <code>SKILL.md</code> and publish it into your {brand} marketplace. It
            lands in the <strong>Agnes Contributed</strong> collection, ready for your team to
            install in Claude Code.
          </>
        ),
      })}
      notes={(data) => (
        <>
          {data.clipboardBlocked && (
            <Note tone="warn">Clipboard blocked — paste the skill manually (⌘V / Ctrl+V).</Note>
          )}
          {published && (
            <Note
              tone="neutral"
              action={{
                label: `Open in ${brand} →`,
                href: published.detail_url,
                variant: 'primary',
              }}
            >
              <strong>Published.</strong> &ldquo;{published.skill_name}&rdquo; is now in your
              marketplace
              {published.granted_group && (
                <>
                  , visible to <strong>{published.granted_group}</strong>
                </>
              )}
              .
            </Note>
          )}
          <Note tone="neutral">
            <strong>What is this?</strong> {brand} turns a recorded process into a governed,
            RBAC-controlled Claude Code skill the whole team can install — one marketplace,
            per-group access, no copy-pasting files around. This page is the landing target for a
            &ldquo;Load skill to {brand}&rdquo; button in your recording tool: it copies the skill
            to the clipboard and opens this page with <code>?prefill=1</code>.
          </Note>
        </>
      )}
      sections={(data) => [source(data)]}
      danger={() => (published ? [removal(published)] : [])}
      loading={<StateView state="loading" message="Loading…" />}
      failed={<StateView state="failed" message="Failed to load groups" />}
    >
      <ToastStack toasts={toasts} />
    </FormPage>
  )
}
