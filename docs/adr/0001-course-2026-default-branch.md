# The course starts from its own branch, `course-2026`

For the 2026–27 *Complex Web Services* course, about twenty students fork MATHutrice. Forks start from the default branch, so for the course the repository's default branch is a course branch, not `main`: first `course-2026`, then the `course-2026-fallback-*` branches that continue it. The course's PRs targeted them (including the **connexion de développement**, #18, and the fork preparation, #19), so that course work could advance without changing `main`.

## Consequences

- The course's work came back to `main` in one pull request, from `dev-cws-2026`, with one commit per topic. Its teaching-only commits did not: the errors planted for an exercise, and the deploy to the course's own hosting.
- The `course-2026*` branches stay as they are, because students' forks are compared against them. New work targets `main`.
