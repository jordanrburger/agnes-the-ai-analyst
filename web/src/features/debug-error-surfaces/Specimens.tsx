import { Button } from '@keboola/design'
import { useState } from 'react'
import { AppLink, DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { chatErrorCopy, chatErrorDetail, chatErrorTone, requestErrorCopy } from '../chat/errorCopy'
import { NoticeRow } from '../chat/NoticeRow'
import { dataUploadError } from '../chat/uploadCopy'
import {
  ERROR_PAGE_CODES,
  STREAM_CASES,
  TOAST_CASES,
  TOAST_KIND,
  UPLOAD_CASES,
  describe,
  failure,
} from './cases'

function Specimen({
  source,
  tone,
  children,
}: {
  source: string
  tone?: string
  children: React.ReactNode
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:border-t tw:border-border tw:py-4">
      <p className="tw:m-0 tw:font-mono tw:text-sm tw:text-muted-foreground tw:break-all">
        {source}
        {tone ? ` · ${tone}` : ''}
      </p>
      {children}
    </div>
  )
}

export function TranscriptSpecimens({ brand }: { brand: string }) {
  return (
    <>
      {STREAM_CASES.map(([kind, message], index) => {
        const tone = chatErrorTone(message, kind)
        const text = chatErrorCopy(brand, message, kind)
        return (
          <Specimen key={index} source={`${kind} — ${message}`} tone={tone}>
            <NoticeRow
              notice={{
                id: `case-${index}`,
                tone,
                text,
                details: chatErrorDetail(message, kind, text) || undefined,
              }}
              onContinue={null}
              onRetry={null}
            />
          </Specimen>
        )
      })}
    </>
  )
}

export function UploadSpecimens({ brand }: { brand: string }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <>
      {UPLOAD_CASES.map(([status, detail], index) => {
        const text = dataUploadError(brand, failure(status, detail))
        return (
          <Specimen key={index} source={describe(status, detail)}>
            <p className="tw:m-0">{text}</p>
            <div>
              <Button variant="secondary" size="small" onClick={() => setOpen(text)}>
                Show in the dialog
              </Button>
            </div>
          </Specimen>
        )
      })}
      <DialogShell
        open={open !== null}
        title="Upload a data file"
        body={<p>CSV, Parquet, or Excel. Max 20 MB.</p>}
        error={open ?? undefined}
        onDismiss={() => setOpen(null)}
        actions={
          <Button variant="invisible" onClick={() => setOpen(null)}>
            Close
          </Button>
        }
      />
    </>
  )
}

export function ToastSpecimens({ brand }: { brand: string }) {
  return (
    <>
      {TOAST_CASES.map(([status, detail], index) => {
        const copy = requestErrorCopy(
          brand,
          failure(status, detail),
          'Could not rename that conversation.',
        )
        return (
          <Specimen
            key={index}
            source={`Could not rename · ${describe(status, detail)}`}
            tone={copy.tone}
          >
            <p className="tw:m-0">{copy.text}</p>
            <div>
              <Button
                variant="secondary"
                size="small"
                onClick={() => toast[TOAST_KIND[copy.tone]](copy.text)}
              >
                Show the toast
              </Button>
            </div>
          </Specimen>
        )
      })}
    </>
  )
}

export function ErrorPageLinks() {
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-3 tw:font-mono tw:text-sm">
      {ERROR_PAGE_CODES.map((code) => (
        <AppLink key={code} href={`/_debug/throw/http/${code}`}>
          {code}
        </AppLink>
      ))}
    </div>
  )
}
