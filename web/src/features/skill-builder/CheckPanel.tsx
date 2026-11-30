import { BuilderItem } from '../../patterns/BuilderShell'
import { StatusMark } from '../../patterns'
import { checkRows } from './check'
import { fieldLabel, isProblemField } from './problems'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const TONE = { fail: 'failed', ok: 'ready' } as const

export function CheckPanel({ builder }: { builder: SkillBuilder }) {
  const { type, check, draft } = builder
  if (!type || !check) return null
  const config = TYPES[type]
  const contents = draft.plugin_source === 'library' ? 'Contents' : 'Bundle'
  const rows = checkRows(check, (field) =>
    isProblemField(field) ? fieldLabel(field, config.bodyLabel, contents) : field,
  )
  return (
    <BuilderItem title={config.checkTitle}>
      {rows.length === 0 ? (
        <StatusMark tone="ready" label="No findings — looks good." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0 tw:text-sm">
          {rows.map((row, index) => (
            <li key={index} className="tw:flex tw:items-baseline tw:gap-2">
              {row.severity === 'fail' || row.severity === 'ok' ? (
                <StatusMark tone={TONE[row.severity]} label={row.severity} />
              ) : (
                <strong>{row.severity}</strong>
              )}
              <span>
                {row.message}
                {row.doc && (
                  <>
                    {' '}
                    <AppLink href={row.doc} external className={TEXT_LINK}>
                      docs
                    </AppLink>
                  </>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {config.source === 'bundle' && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Layout and contents only. The full security review runs when you save.
        </p>
      )}
    </BuilderItem>
  )
}
