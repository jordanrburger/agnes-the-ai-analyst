### Fixed
- **An access request closes once the person can open the artifact.** When an
  artifact is opened to everyone, made public or shared with the requester,
  their pending access request now ends as "They already had access" instead
  of staying pending, and changing the audience or visibility closes it at
  once rather than at the next periodic sweep.
