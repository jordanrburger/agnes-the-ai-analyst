import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useEffect, useState, type ReactNode } from 'react'
import { Note, ViewerLeadPanel } from '../../patterns'
import { useBrand } from '../../brand'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { viewerApi, VIEWER_KEYS } from '../artifact-viewer/api'
import { Contents, useSpaceTrail, type SpaceSearch } from '../artifact-viewer/contents'
import type { PageItem } from './api'
import { draftKey, type SwitchResult } from './pages'
import { editChatPath } from './RefusedView'

export const CONTENTS_KEY = 'artifact-viewer:contents'
const REFOCUS_KEY = 'artifact-editor:contents-focus'

function askRefocus() {
  try {
    window.sessionStorage.setItem(REFOCUS_KEY, '1')
  } catch {
    return
  }
}

function takeRefocus(): boolean {
  try {
    const asked = window.sessionStorage.getItem(REFOCUS_KEY) === '1'
    window.sessionStorage.removeItem(REFOCUS_KEY)
    return asked
  } catch {
    return false
  }
}

export function readContentsChoice(): boolean | null {
  try {
    const saved = window.sessionStorage.getItem(CONTENTS_KEY)
    return saved === null ? null : saved === '1'
  } catch {
    return null
  }
}

export function writeContentsChoice(open: boolean) {
  try {
    window.sessionStorage.setItem(CONTENTS_KEY, open ? '1' : '0')
  } catch {
    return
  }
}

export function useEditorPlace(artifactId: string | null, search: SpaceSearch) {
  const { api } = useRouteContext({ from: '__root__' })
  const artifact = useQuery({
    queryKey: VIEWER_KEYS.artifact(artifactId ?? ''),
    queryFn: viewerApi(api, artifactId ?? '').artifact,
    enabled: artifactId !== null,
    staleTime: 60_000,
  })
  const context = useQuery({
    queryKey: DETAIL_KEYS.context(artifactId ?? ''),
    queryFn: () => artifactDetailApi(api).context(artifactId ?? ''),
    enabled: artifactId !== null && !!artifact.data && artifact.data.status !== 'trashed',
    staleTime: 60_000,
  })
  const spacesOn = !!context.data?.knowledge_spaces_enabled && !!context.data?.space_reader_enabled
  const trail = useSpaceTrail(
    api,
    artifactId ?? '',
    artifact.data?.share_id,
    search,
    spacesOn && artifactId !== null,
  )
  const appearsIn = useQuery({
    queryKey: ['artifact-detail', artifactId ?? '', 'spaces'],
    queryFn: () => artifactDetailApi(api).spaces(artifactId ?? ''),
    enabled: spacesOn && artifactId !== null && trail.steps.length === 0,
    staleTime: 60_000,
  })
  const hasContents =
    artifactId !== null &&
    !trail.pending &&
    (!!context.data?.has_pages ||
      (spacesOn &&
        (trail.steps.length > 0 ||
          !!context.data?.is_space ||
          (appearsIn.data?.data.length ?? 0) > 0)))
  return {
    api,
    failed: artifact.isError,
    spacesOn,
    artifact: artifact.data ?? null,
    isSpace: spacesOn && !!context.data?.is_space,
    trail,
    hasContents,
  }
}

export function EditorContents({
  place,
  artifactId,
  pageId,
  pages,
  changed,
  currentDirty,
  treeEnabled,
  busy,
  onOpen,
  onNavigate,
  onClose,
  tools,
}: {
  place: ReturnType<typeof useEditorPlace>
  artifactId: string
  pageId: string | null
  pages: readonly PageItem[]
  changed: ReadonlySet<string> | undefined
  currentDirty: boolean
  treeEnabled: boolean
  busy: boolean
  onOpen: (pageId: string | null) => Promise<SwitchResult>
  onNavigate: (href: string) => void
  onClose: () => void
  tools: (moving: PageItem | null, setMoving: (page: PageItem | null) => void) => ReactNode
}) {
  const template = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.edit_prompt
  const brand = useBrand()
  const [problem, setProblem] = useState<Extract<SwitchResult, { ok: false }> | null>(null)
  const [moving, setMoving] = useState<PageItem | null>(null)
  useEffect(() => {
    if (!takeRefocus()) return
    const timer = window.setTimeout(() => {
      document
        .querySelector<HTMLElement>('aside[aria-label="Contents"] [aria-current="page"]')
        ?.focus()
    }, 300)
    return () => window.clearTimeout(timer)
  }, [])
  const open = async (target: string | null) => {
    if (busy || target === pageId) return
    setProblem(null)
    askRefocus()
    const name = target ? pages.find((page) => page.id === target)?.title : null
    const result = await onOpen(target)
    if (!result.ok)
      setProblem({ ...result, message: name ? `${name}: ${result.message}` : result.message })
  }
  const handoff = problem?.handoff
  const askHref =
    handoff && template
      ? editChatPath(
          template,
          pages.find((page) => page.id === handoff.pageId)?.title ?? '',
          handoff.artifactId,
          handoff.pageId,
        )
      : null
  const a = place.artifact
  return (
    <ViewerLeadPanel label="Contents" onClose={onClose}>
      {a ? (
        <Contents
          api={place.api}
          id={artifactId}
          title={a.title || 'Untitled artifact'}
          url={a.url}
          shareId={a.share_id}
          isSpace={place.isSpace}
          trail={place.trail.steps}
          pageId={pageId ?? undefined}
          spaces={place.spacesOn}
          edit={{
            openPage: (target) => void open(target),
            navigate: onNavigate,
            hint: (target) =>
              target && pages.find((p) => p.id === target)?.source_type !== 'markdown'
                ? `HTML page, edited with ${brand.full}`
                : undefined,
            changed: (target) =>
              target === pageId ? currentDirty : changed?.has(draftKey(target)) === true,
            action: treeEnabled
              ? (target) => {
                  const page = pages.find((p) => p.id === target)
                  return page ? (
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      disabled={busy}
                      aria-label={`Move ${page.title}`}
                      onClick={() => setMoving(page)}
                    >
                      Move
                    </Button>
                  ) : null
                }
              : undefined,
            footer: (
              <div className="tw:flex tw:flex-col tw:gap-2">
                {problem && (
                  <Note
                    tone="warn"
                    action={
                      askHref
                        ? {
                            label: `Edit with ${brand.full}`,
                            onClick: () => window.location.assign(askHref),
                          }
                        : undefined
                    }
                    onDismiss={() => setProblem(null)}
                  >
                    {problem.message}
                  </Note>
                )}
                {tools(moving, setMoving)}
              </div>
            ),
          }}
        />
      ) : null}
    </ViewerLeadPanel>
  )
}
