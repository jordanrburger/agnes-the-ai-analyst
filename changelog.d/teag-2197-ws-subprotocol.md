### Fixed
- **Hosted Streamlit apps render again instead of a blank page.** The WebSocket
  bridge in front of a hosted app now passes the subprotocol the browser asks
  for (Streamlit always asks for `streamlit`) to the app and answers with the
  app's choice, so the browser no longer drops the socket. A message from the
  app to the browser can now be up to 200 MB (Streamlit's own default limit);
  before, anything over 1 MB, such as a chart over a large dataframe, closed the
  socket.
