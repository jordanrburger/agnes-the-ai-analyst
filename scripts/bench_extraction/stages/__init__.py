"""Stages: judges that post-process another arm's output.

A stage cannot extract; it rules on candidates a base arm already produced. It
reaches the bench through `adapters/`, which wrap a base arm so the stage
satisfies the same `Arm` protocol and is scored by the unchanged `score()`.
"""
