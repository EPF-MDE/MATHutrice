# MATHutrice

LLM-based tutor that helps EPF first-year students practise mathematical tools through notions, competences and training.

## Language

### Learning

**Notion**:
A mathematical topic a Student picks and practises, such as trigonometry or logarithms. It groups **competences**.
_Avoid_: subject, chapter, course

**Competence**:
One thing a Student learns to do within a **notion**, at one of three levels: basique, solide or expert. Exercises target competences, and each Student has a score per competence.
_Avoid_: skill, notion

**Référentiel**:
The list, kept in the code, of every **notion** and its **competences**, each with a stable key. It is the source of truth: at startup, the ones missing from the database are copied there, and the ones already there are not updated. It names each competence by a code such as `tr01`; the database gives the same competence a UUID and stores the code beside it.
_Avoid_: syllabus, seed data

### Authentication

**Connexion de développement** (`AUTH_MODE=dev`):
Sign-in without an identity provider: you pick an email address and a role (Student, Teacher or Admin) and are signed in as that user, with no proof of identity. It does not depend on any pre-existing user. It only exists when `AUTH_MODE=dev` and must never be used in production.
_Avoid_: impersonation, usurpation, fake login

**Impersonation**:
A really authenticated Admin views the application as another user, then switches back to their own account. It assumes a real sign-in behind it, unlike the **connexion de développement**.
_Avoid_: connexion de développement, dev login

### LLM

**LLM endpoint**:
The OpenAI-compatible API every LLM call goes through, set by `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. The self-hosted gateway and Mistral are both LLM endpoints.
_Avoid_: Mistral (when meaning the endpoint in general)
