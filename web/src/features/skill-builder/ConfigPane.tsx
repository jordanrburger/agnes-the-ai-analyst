import { Note, StateView } from '../../patterns'
import { AccessSection } from './AccessSection'
import { CheckPanel } from './CheckPanel'
import { ComponentPicker } from './ComponentPicker'
import { ConfirmDialogs } from './ConfirmDialogs'
import { ContentSection } from './ContentSection'
import { GroupPicker } from './GroupPicker'
import { IdentitySection } from './IdentitySection'
import { ProblemsNote } from './ProblemsNote'
import { ReviewBanner } from './ReviewBanner'
import { NO_REVIEW_BODY, NO_REVIEW_LEAD, type Home } from './types'
import type { SkillBuilder } from './useSkillBuilder'

export function ConfigPane({
  builder,
  home,
  destination,
}: {
  builder: SkillBuilder
  home: Home
  destination: string
}) {
  const { boot, type, editing, noReview, noReviewDismissed, dismissNoReview } = builder
  if (boot.kind === 'opening') return <StateView state="loading" message="Opening…" />
  return (
    <>
      {noReview && !noReviewDismissed && (
        <Note
          role="alert"
          tone="warn"
          heading={NO_REVIEW_LEAD}
          actions={[{ label: 'Got it', onClick: dismissNoReview }]}
        >
          {NO_REVIEW_BODY}
        </Note>
      )}
      <ProblemsNote builder={builder} />
      {boot.kind === 'failed' || !type ? (
        <Note tone="neutral" actions={[{ label: `Back to the ${home.label}`, href: home.href }]}>
          Nothing to build here yet.
        </Note>
      ) : (
        <>
          <ReviewBanner builder={builder} home={home} />
          <CheckPanel builder={builder} />
          <IdentitySection builder={builder} />
          <ContentSection builder={builder} />
          <AccessSection builder={builder} destination={destination} />
          <Note tone="neutral">
            {editing
              ? 'Changes go live when you press Save changes. Nothing is kept in this browser while you edit a published item.'
              : 'Your work is kept in this browser as you type. Save to Library publishes it with the access you chose above.'}
          </Note>
          <ComponentPicker builder={builder} />
          <GroupPicker builder={builder} />
          <ConfirmDialogs builder={builder} />
        </>
      )}
    </>
  )
}
