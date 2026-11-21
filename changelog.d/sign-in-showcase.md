### Changed
- **Sign-in shows Agnes at work.** On screens 1024px and wider, every
  sign-in page puts the form on the left and, on the right, a panel with the
  light field and a column of example cards scrolling slowly upward:
  dashboard number tiles with their graphs (marked "Example data"), a glass-bot
  agent that sent a report, a question with Agnes's answer and a team of
  agents at work. Each kind of page tells its own story: request access and
  account setup show what a new person gets, password reset shows how access
  is kept safe, and log out shows the agents that keep working while you are
  away. Phones and narrow windows keep the single centred panel.
- The operator's logo appears on every sign-in page, not only the first one,
  and sits on a light chip in dark mode so a dark logo stays readable.
- An instance with no name set says "Agnes" on its sign-in pages instead of
  the placeholder "AI Harness"; `/api/auth/login-options` returns
  `instance_name`, empty in that case.
- An instance with one sign-in method opens that method's page straight
  away (password or email link), and the email page shows the error a failed
  link request came back with.
- With the new look and a brand colour, the light fields and AI gradient
  follow the brand in dark mode too, on every page.
