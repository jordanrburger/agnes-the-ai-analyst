### Added
- **Topics with an agent are reachable from the conversation.** The conversation's ⋯ menu, and the same ⋯ on the
  agent's row in the Agents list, start a topic at once with no title to type: it is called New topic until its first
  answer, then named from what you asked, and Rename topic… changes it. Open topics show under their agent in the
  Agents list and in the conversation history menu. The rail's + button and title field for a new topic are gone.
- **Display menu on the Agents list.** The sliders button beside + chooses whether topics, done topics and each
  agent's last message show, and orders agents by recent activity or by name. Done topics are hidden by default.
  Without the last message the rows shrink to one line with a smaller picture.
- **Show or hide an agent's topics.** An agent with open topics has an arrow beside its row in the Agents list that
  shows or hides its topics; the open agent's topics show by default and the list remembers your choice.
- **Continue from here (new topic).** A finished answer's ⋯ starts a topic holding the conversation up to that answer,
  with a "Continued from" line linking back; the agent knows the context from its first reply. Copied messages carry no
  tokens or spend and session analysis does not read them. `POST /api/v1/agent-threads/{session_id}/continue`,
  `agnes chat topic continue`.
- **Delete a topic.** Delete topic… in a topic's ⋯ asks first, then removes the topic and its messages for good; a topic
  an agent task delivers into is marked done instead. `DELETE /api/v1/agent-threads/{session_id}`,
  `agnes chat topic delete`.
