### Changed
- **Account emails share one new layout and say what happens next.** Invites,
  password resets, sign-in links, artifact guest invites and the deployment
  doctor's test email now use one template. A header band in the instance's
  own primary colour names its AI analyst (the instance brand); the message
  sits below it as a speech bubble with a heading that says who did what, a
  button in the same primary colour, and a footer that says why the email
  arrived. A pale brand colour switches to dark text on the band and the
  button so both stay readable. Invites name the person who sent them. With
  the `connect_page` switch on, they also say the next step is connecting the
  instance to Claude or another AI tool. A self-requested setup link no longer
  claims an administrator created the account. An admin-started password
  reset names the admin instead of asking "if that was you". The guest invite
  drops the word "artifact", and the doctor's test email now shows the real
  layout.
