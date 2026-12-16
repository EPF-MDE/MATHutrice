# The course starts from its own branch, `course-2026`

> **Status: no longer in force since 15 December 2026.** `main` is the default branch again, and new work targets `main`. The rest of this page is the decision as it held during the course.

For the 2026–27 *Complex Web Services* course, about twenty students forked MATHutrice. Forks start from the default branch, so for the course the repository's default branch was a course branch, not `main`: first `course-2026`, then the `course-2026-fallback-*` branches that continued it. The course's PRs targeted them (including the **connexion de développement**, #18, and the fork preparation, #19), so that course work could advance without changing `main`.

## Consequences

- The course's work comes back to `main` in one pull request, from `dev-cws-2026`, with one commit per topic. Its teaching-only commits do not: the errors planted for an exercise, and the deploy to the course's own hosting.
- The `course-2026*` branches stay as they are, because students' forks are compared against them: nothing is merged into them any more.
