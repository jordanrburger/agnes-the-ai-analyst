### Added
- **React to artifact comments.** Every comment and reply in an artifact's
  Comments panel now has thumbs up, thumbs down and heart Reactions with their
  counts; rest the pointer on a count to see who reacted. One Reaction per
  person per comment: click it again to take it back, or pick another to
  switch. Anyone who may reply can react, never to their own comment. Nobody is
  notified. API: `PUT /api/artifacts/{id}/comments/{thread_id}/reactions`, and
  every thread and reply carries `reactions`.
