### Changed
- **Account emails share one new layout and say what happens next.** Invites,
  password resets, sign-in links, artifact guest invites and the deployment
  doctor's test email now use one template: the instance mark and name above
  a white card, a heading that says who did what, a black pill button, and a
  footer that says why the email arrived. The default instance shows the
  Agnes orb as its mark; an instance with its own logo shows a monogram in its
  primary colour. The orb loads from the instance's own address, and nothing
  else is fetched. Invites name the person who sent them. With the `connect_page`
  switch on, they also say the next step is connecting the instance to Claude
  or another AI tool. A self-requested setup link no longer claims an
  administrator created the account. An admin-started password reset names
  the admin instead of asking "if that was you". The guest invite drops the
  word "artifact", and the doctor's test email now shows the real layout.
