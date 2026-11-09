### Fixed
- **Session analysis records a chat run that ended without a reply.** A
  conversation whose last turn ran tools and stored no answer now counts as an
  `abrupt_termination`, decided by that recorded fact rather than the model's
  opinion. The rule was meant to cover this and never fired on chat. A question
  still waiting for a person and an unattended run, which can finish by acting
  through a tool, keep the model's verdict. No AI call or prompt change;
  conversations already analysed keep their verdict until they are analysed
  again.
