import { Button, FileUpload, FormGroup, Label } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { AppThumb } from '../data-apps-index/appArt'
import { CompactDropZone } from './CompactDropZone'
import { FilesUnavailableNotice } from './FilesUnavailableNotice'
import { dataAppDetailApi } from './api'
import { useFilesQuery } from './useFilesQuery'
import { DETAIL_QUERY_KEY, FILES_QUERY_KEY } from './keys'
import type { DataAppDetail } from './types'

const TYPES = new Map([
  ['image/png', 'png'],
  ['image/jpeg', 'jpg'],
  ['image/webp', 'webp'],
])
const MAX_BYTES = 5 * 1024 * 1024
const MIN_WIDTH = 320
const MIN_HEIGHT = 180
const MAX_SIDE = 4096
const COVER_PATH = /^_cover\.(png|jpe?g|webp)$/

async function problemWith(file: File): Promise<string | null> {
  if (!TYPES.has(file.type)) return 'Use a PNG, JPEG or WebP image.'
  if (file.size > MAX_BYTES) return 'The image is larger than 5 MB.'
  try {
    const bitmap = await createImageBitmap(file)
    const { width, height } = bitmap
    bitmap.close()
    if (width < MIN_WIDTH || height < MIN_HEIGHT) {
      return `The image is ${width}×${height}; it must be at least ${MIN_WIDTH}×${MIN_HEIGHT}.`
    }
    if (width > MAX_SIDE || height > MAX_SIDE) {
      return `The image is ${width}×${height}; the longest side can be at most ${MAX_SIDE} px.`
    }
  } catch {
    return 'This file could not be read as an image.'
  }
  return null
}

export function CoverDialog({
  api,
  app,
  open,
  onClose,
}: {
  api: ApiClient
  app: DataAppDetail
  open: boolean
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [picked, setPicked] = useState<File | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [preview, setPreview] = useState<string | null>(null)

  const { query: list, unavailableReason } = useFilesQuery(api, app.slug, open)
  const unavailable = open && unavailableReason !== null
  const covers = (list.data?.files ?? []).filter((f) => COVER_PATH.test(f.path))
  const current = covers[0]
  const currentUrl = current
    ? `${app.url}_files/${current.path}?v=${encodeURIComponent(current.updated_at ?? '')}`
    : null

  useEffect(() => {
    if (!picked) {
      setPreview(null)
      return
    }
    const url = URL.createObjectURL(picked)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [picked])

  useEffect(() => {
    if (!open) {
      setPicked(null)
      setProblem(null)
    }
  }, [open])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: FILES_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({ queryKey: ['data-apps'] }),
    ])

  const save = useMutation({
    mutationFn: async (file: File) => {
      for (const old of covers) await client.deleteFile(app.slug, old.path)
      const name = `_cover.${TYPES.get(file.type) ?? 'png'}`
      await client.putFile(app.slug, name, new File([file], name, { type: file.type }))
    },
    onSuccess: () => {
      toast('Cover image saved', 'success')
      onClose()
      return refresh()
    },
    onError: (e: unknown) => toast.error(humanError(e)),
  })
  const remove = useMutation({
    mutationFn: async () => {
      for (const old of covers) await client.deleteFile(app.slug, old.path)
    },
    onSuccess: () => {
      toast('Cover image removed', 'success')
      onClose()
      return refresh()
    },
    onError: (e: unknown) => toast.error(humanError(e)),
  })

  const choose = async (file: File | null) => {
    setPicked(file)
    setProblem(file ? await problemWith(file) : null)
  }
  const busy = save.isPending || remove.isPending

  return (
    <DialogShell
      open={open}
      title="Cover image"
      body="The picture on the app's card. Without one, a picture is drawn from the app's name."
      onDismiss={onClose}
      actions={
        <>
          {current && (
            <Button type="button" variant="danger" disabled={busy} onClick={() => remove.mutate()}>
              Remove cover
            </Button>
          )}
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={busy || !picked || problem !== null ? 'secondary' : 'primary'}
            disabled={busy}
            disabledReason={
              unavailable
                ? 'The app’s files cannot be read right now.'
                : !picked
                  ? 'Pick an image first.'
                  : (problem ?? undefined)
            }
            onClick={() => picked && save.mutate(picked)}
          >
            {save.isPending ? 'Saving…' : 'Save cover'}
          </Button>
        </>
      }
    >
      <div
        style={{
          height: 160,
          borderRadius: 'var(--ds-radius-lg)',
          overflow: 'hidden',
          background: 'var(--ds-surface-sunken)',
        }}
      >
        {preview || currentUrl ? (
          <img
            src={preview ?? currentUrl ?? ''}
            alt=""
            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
          />
        ) : (
          <div style={{ display: 'grid', placeItems: 'center', height: '100%' }}>
            <AppThumb
              name={app.name}
              slug={app.slug}
              description={app.effective_description}
              size={96}
            />
          </div>
        )}
      </div>
      {unavailable ? (
        <FilesUnavailableNotice reason={unavailableReason ?? ''} />
      ) : (
        <FormGroup>
          <Label htmlFor="cover-picker">Choose an image</Label>
          <FileUpload
            maxFiles={1}
            multiple={false}
            onFilesChange={(files) => void choose(files[0] ?? null)}
          >
            <CompactDropZone inputId="cover-picker" hint="Drag an image here or click to browse" />
            {picked && <FileUpload.FileList files={[picked]} onRemove={() => void choose(null)} />}
          </FileUpload>
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            PNG, JPEG or WebP, up to 5 MB, at least {MIN_WIDTH}×{MIN_HEIGHT} px. A wide picture
            (16:9) fits the card best.
          </p>
          {problem && <FormGroup.Error role="alert">{problem}</FormGroup.Error>}
        </FormGroup>
      )}
    </DialogShell>
  )
}
