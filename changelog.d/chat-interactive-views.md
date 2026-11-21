### Added
- **Chat answers can carry an interactive view.** When an answer is something you work with, Agnes
  can draw it as a native view inside the answer instead of a wall of text: key numbers, a chart or
  table you can filter, sort and search, a checklist you can tick, a week planner you can step
  through day by day, a timeline of runs, progress toward goals, or options side by side that you
  can pick from. Short questions still get short answers. Views are validated before they are drawn
  (unsafe links and unknown parts are left out, and the answer says so), buttons only send a follow-
  up message or open a link, and ticks and picks stay in your browser without changing any record.
  Your next message carries what you selected, so "compare the second and third" or "plan the open
  items" works without repeating yourself. Every chart and table can be expanded to a larger window,
  copied or downloaded as CSV, and any table row can be dropped into your next question with one
  click. On a phone, tables turn into record cards. Slack and Teams get the same view as headings,
  fields, tables and charts. The model is taught the format only while the new `chat_views` switch
  is on (admin server config, `features.chat_views`, off by default); the chat always draws a view
  it receives.
