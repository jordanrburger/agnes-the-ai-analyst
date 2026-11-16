import { ButtonInline } from '@keboola/design'
import { FolderIcon, FileIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { Fragment, useEffect, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { IndexBody, StateView, Timestamp, formatBytes, type Column } from '../../patterns'
import { computersApi, filesKey } from './api'
import {
  HOME_PATH,
  ROOTS,
  crumbs,
  isAsleep,
  joinPath,
  parentPath,
  rootOf,
  type Computer,
  type ComputerFile,
} from './model'

export function FilesSection({ computer }: { computer: Computer }) {
  const [path, setPath] = useState(HOME_PATH)
  useEffect(() => setPath(HOME_PATH), [computer.id])
  const awake = !isAsleep(computer) && computer.status !== 'error'
  const files = useQuery({
    queryKey: filesKey(computer.id, path),
    queryFn: () => computersApi.files(computer.id, path),
    enabled: awake,
    retry: false,
  })
  const up = parentPath(path)
  const columns: Column<ComputerFile>[] = [
    {
      id: 'name',
      header: 'Name',
      cell: (file) =>
        file.type === 'dir' || file.type === 'directory' ? (
          <ButtonInline onClick={() => setPath(joinPath(path, file.name))}>
            <FolderIcon aria-hidden size={14} /> {file.name}
          </ButtonInline>
        ) : (
          <span>
            <FileIcon aria-hidden size={14} /> {file.name}
          </span>
        ),
    },
    {
      id: 'size',
      header: 'Size',
      cell: (file) =>
        file.type === 'dir' || file.type === 'directory' ? '—' : formatBytes(file.size),
    },
    {
      id: 'modified',
      header: 'Modified',
      cell: (file) => <Timestamp value={new Date(file.mtime * 1000)} />,
    },
  ]
  if (!awake)
    return (
      <StateView
        state="empty"
        message="Files are listed while the computer is awake. Start it to browse them."
      />
    )
  return (
    <>
      <nav aria-label="Folder">
        {ROOTS.map((root, index) => (
          <Fragment key={root.path}>
            {index > 0 ? <span aria-hidden> | </span> : null}
            {root.path === rootOf(path).path && path === root.path ? (
              <span aria-current="page">{root.label}</span>
            ) : (
              <ButtonInline onClick={() => setPath(root.path)}>{root.label}</ButtonInline>
            )}
          </Fragment>
        ))}
        {crumbs(path)
          .slice(1)
          .map((crumb, index, rest) => (
            <Fragment key={crumb.path}>
              <span aria-hidden> / </span>
              {index === rest.length - 1 ? (
                <span aria-current="page">{crumb.label}</span>
              ) : (
                <ButtonInline onClick={() => setPath(crumb.path)}>{crumb.label}</ButtonInline>
              )}
            </Fragment>
          ))}
        {up ? <ButtonInline onClick={() => setPath(up)}>Up one folder</ButtonInline> : null}
      </nav>
      <IndexBody<ComputerFile>
        columns={columns}
        rows={files.data}
        rowKey={(file) => file.name}
        state={
          files.isPending
            ? 'loading'
            : files.isError
              ? 'failed'
              : (files.data?.length ?? 0) === 0
                ? 'empty'
                : 'ready'
        }
        messages={{
          loading: 'Loading files',
          empty: 'This folder is empty.',
          failed: `Could not list this folder. ${files.isError ? humanError(files.error) : ''}`,
        }}
        onRetry={() => void files.refetch()}
      />
    </>
  )
}
