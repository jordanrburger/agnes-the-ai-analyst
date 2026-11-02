### Internal
- The streamed-answer cost ratchet (parse amplification at most 6×, DOM churn
  at most 1.5×) runs again, now against the React chat's `AnswerMarkdown`
  (`web/src/features/chat/AnswerMarkdown.cost.test.tsx`), replacing the
  deleted `web/gates/chat-stream.spec.ts`.
