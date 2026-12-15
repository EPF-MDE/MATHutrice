from mathutrice.fonctions_python.base_generator import (
    call_llm,
    generate_test,
    display_score,
    print_question_header,
    parse_json,
    logger,
)
from mathutrice.fonctions_python.verifier import apply_verification


QCM_FORMAT = """
{
  "question": "Texte de la question",
  "options": ["rép1", "rép2", "rép3", "rép4"],
  "answer": "la bonne réponse (doit être identique à l'une des options)"
}
"""


def build_prompt(notion_nom: str, competence: dict) -> str:
    return f"""
Tu es un tuteur de mathématiques pour des étudiants de première année d'université.
Ta tâche est de générer UNE question QCM de mathématiques.

Informations :
- Notion : {notion_nom}
- Code compétence : {competence["code"]}
- Compétence ciblée : {competence["nom"]}
- Niveau : {competence["niveau"]}
- Score actuel : {competence["score"]}

Contraintes pédagogiques :
- La question doit évaluer principalement la compétence ciblée.
- La question doit être adaptée au niveau de la compétence.
- L'énoncé doit être clair et sans ambiguïté.
- Les calculs doivent être mathématiquement corrects.
- Une seule réponse parmi les options est correcte.
- Les 3 mauvaises réponses doivent être plausibles et liées à des erreurs fréquentes.
- Évite les questions trop générales : l'exercice doit permettre de vérifier si la compétence est maîtrisée.

Règles de sortie — TRÈS IMPORTANT :
- Réponds UNIQUEMENT avec un JSON valide, rien d'autre.
- Pas de texte avant ou après le JSON.
- Pas de markdown, pas de balises ```json.
- Le champ "answer" doit être une chaîne identique à l'une des options.

Format attendu :
{QCM_FORMAT}
"""


def parse_and_validate(raw: str) -> dict:
    data = parse_json(raw)

    question = data.get("question", "").strip()
    options = data.get("options", [])
    answer = data.get("answer", "")

    if not question:
        raise ValueError("Le champ 'question' est vide.")

    if not isinstance(options, list) or len(options) != 4:
        raise ValueError(
            f"'options' doit contenir exactement 4 éléments, reçu : {len(options)}."
        )

    if not all(isinstance(o, str) and o.strip() for o in options):
        raise ValueError("Toutes les options doivent être des chaînes non vides.")

    if not isinstance(answer, str) or answer.strip() not in options:
        raise ValueError(
            f"'answer' doit être identique à l'une des options. "
            f"Reçu : {type(answer).__name__}, {len(str(answer))} caractères"
        )

    return {"question": question, "options": options, "answer": answer.strip()}


def post_process(question: dict) -> dict:
    question = apply_verification(question)
    if question.get("corrected"):
        logger.warning("Réponse de Mistral corrigée par SymPy.")
    return question


def generate_qcm_question(notion_nom: str, competence: dict) -> dict | None:
    prompt = build_prompt(notion_nom=notion_nom, competence=competence)

    return call_llm(prompt, notion_nom, parse_and_validate, post_process)


def generate_qcm_test(notion_nom: str, competences: list[dict]) -> list[dict]:
    questions = []

    for competence in competences:
        question = generate_qcm_question(notion_nom, competence)

        if question is not None:
            question["competence_cible"] = competence
            questions.append(question)

    return questions


def ask_question(index: int, total: int, q: dict) -> tuple[bool, str]:
    verified = q.get("verified", False)
    corrected = q.get("corrected", False)

    if corrected:
        status = "⚠ corrigée par SymPy"
    elif verified:
        status = "✅ vérifiée"
    else:
        status = "🔵 non vérifiée"

    print_question_header(index, total, status)
    print(f"\n{q['question']}\n")

    for i, option in enumerate(q["options"], 1):
        print(f"  {i}. {option}")

    while True:
        raw = input("\nVotre réponse (1-4) : ").strip()
        if raw.isdigit() and 1 <= int(raw) <= 4:
            break
        print("  ⚠ Entrez un chiffre entre 1 et 4.")

    chosen = q["options"][int(raw) - 1]
    correct = chosen == q["answer"]

    if correct:
        print("  ✅ Correct !")
    else:
        print(f"  ❌ Incorrect. La bonne réponse était : {q['answer']}")

    return correct, chosen


def run_test(questions: list[dict]) -> None:
    if not questions:
        print("Aucune question disponible. Abandon.")
        return

    total = len(questions)
    score = 0

    for i, q in enumerate(questions, 1):
        correct, _ = ask_question(i, total, q)
        if correct:
            score += 1

    display_score(score, total, "QCM")
