import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { dataAppCodeApi, type CodeChanges, type CodeFile, type CodeTree } from './api'
import { CODE_CHANGES_KEY, CODE_FILE_KEY, CODE_TREE_KEY } from './keys'

export interface CodeSession {
  slug: string
  editable: boolean
  openPath: string
  open: (path: string) => void
  showDiff: boolean
  setShowDiff: (on: boolean) => void
  tree: UseQueryResult<CodeTree>
  file: UseQueryResult<CodeFile>
  baseFile: UseQueryResult<CodeFile>
  changes: UseQueryResult<CodeChanges>
}

export function useCodeSession({
  api,
  slug,
}: {
  api: ApiClient
  app: DataAppDetail
  slug: string
}): CodeSession {
  const client = useMemo(() => dataAppCodeApi(api), [api])
  const [picked, setPicked] = useState('')
  const [showDiff, setShowDiff] = useState(false)
  const tree = useQuery({
    queryKey: CODE_TREE_KEY(slug, undefined, undefined),
    queryFn: () => client.tree(slug, {}),
  })
  const entries = tree.data?.entries
  const openPath =
    picked ||
    entries?.find((entry) => !entry.binary && entry.status !== 'D')?.path ||
    entries?.find((entry) => entry.status !== 'D')?.path ||
    ''
  const sha = tree.data?.sha
  const baseSha = tree.data?.base_sha ?? undefined
  const entry = entries?.find((candidate) => candidate.path === openPath)
  const file = useQuery({
    queryKey: CODE_FILE_KEY(slug, sha, openPath),
    queryFn: () => client.file(slug, openPath, sha),
    enabled: Boolean(sha && openPath),
  })
  const baseFile = useQuery({
    queryKey: CODE_FILE_KEY(slug, baseSha, openPath),
    queryFn: () => client.file(slug, openPath, baseSha),
    enabled: Boolean(showDiff && baseSha && openPath && entry?.status === 'M'),
  })
  const changes = useQuery({
    queryKey: CODE_CHANGES_KEY(slug, undefined, undefined),
    queryFn: () => client.changes(slug, {}),
  })
  return {
    slug,
    editable: false,
    openPath,
    open: setPicked,
    showDiff,
    setShowDiff,
    tree,
    file,
    baseFile,
    changes,
  }
}
