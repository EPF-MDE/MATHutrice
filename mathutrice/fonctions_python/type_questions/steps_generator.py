from mathutrice import rag
from mathutrice.fonctions_python.base_generator import (
    call_llm,
    generate_test,
    display_score,
    print_test_header,
    print_question_header,
    parse_json,
    logger,
)
from mathutrice.fonctions_python.type_questions.qro_generator import evaluate_answer


STEPS_FORMAT = """
{
  "enonce": "Texte complet du problème à résoudre",
  "questions": [
    "Étape 1 : question sur la première sous-étape",
    "Étape 2 : question sur la deuxième sous-étape",
    "Étape n : question sur la dernière sous-étape"
  ],
  "correct_answers": [
    "Réponse attendue à l'étape 1",
    "Réponse attendue à l'étape 2",
    "Réponse attendue à l'étape n"
  ],
  "competences_associees": [
    "tr01",
    "tr04",
    "tr16"
  ]
}
"""


def build_prompt(notion_nom: str, competences: list, contexte: str = "") -> str:
    return f"""
Tu es un tuteur de mathématiques pour des étudiants de première année d'université.
Ta tâche est de générer UN exercice de mathématiques décomposé en étapes.

Informations :
- Notion : {notion_nom}
- Compétences ciblées : {competences}

Contraintes pédagogiques :
- L'exercice doit regrouper plusieurs compétences qui fonctionnent bien ensemble.
- Chaque étape doit évaluer principalement UNE compétence de la liste fournie.
- Chaque compétence utilisée doit correspondre à une étape de résolution.
- L'énoncé doit présenter un problème complet à résoudre.
- Décompose la résolution en étapes dans l'ordre logique exact.
- Chaque étape doit être une sous-question précise et indépendante.
- Les étapes doivent permettre d'identifier exactement où l'étudiant fait une erreur.
- Il doit y avoir entre 3 et 6 étapes.
- Chaque correct_answer doit être la réponse attendue à l'étape correspondante.
- Les calculs doivent être mathématiquement corrects.
- N'utilise pas forcément toutes les compétences si la liste est trop longue.
- Choisis les compétences les plus cohérentes entre elles pour construire un exercice progressif.

Exemple de logique attendue :
Si les compétences ciblées sont :
- Développer une expression
- Factoriser une expression
- Résoudre une équation-produit

Alors l'exercice peut demander de résoudre une équation en commençant par développer,
puis factoriser, puis utiliser la propriété du produit nul.

{contexte}Règles de sortie — TRÈS IMPORTANT :
- Réponds UNIQUEMENT avec un JSON valide, rien d'autre.
- Pas de texte avant ou après le JSON.
- Pas de markdown, pas de balises ```json.
- "questions" et "correct_answers" doivent avoir exactement la même longueur.
- Chaque étape doit indiquer le nom de la compétence travaillée.

Format attendu :
{STEPS_FORMAT}
"""


def parse_and_validate(raw: str) -> dict:
    data = parse_json(raw)

    enonce = data.get("enonce", "").strip()
    questions = data.get("questions", [])
    correct_answers = data.get("correct_answers", [])

    if not enonce:
        raise ValueError("Le champ 'enonce' est vide.")

    if not isinstance(questions, list) or len(questions) == 0:
        raise ValueError("Le champ 'questions' doit être une liste non vide.")

    if not isinstance(correct_answers, list) or len(correct_answers) == 0:
        raise ValueError("Le champ 'correct_answers' doit être une liste non vide.")

    if len(questions) != len(correct_answers):
        raise ValueError(
            f"'questions' ({len(questions)}) et 'correct_answers' ({len(correct_answers)}) "
            f"doivent avoir la même longueur."
        )

    if not all(isinstance(q, str) and q.strip() for q in questions):
        raise ValueError("Toutes les questions doivent être des chaînes non vides.")

    if not all(isinstance(a, str) and a.strip() for a in correct_answers):
        raise ValueError(
            "Toutes les correct_answers doivent être des chaînes non vides."
        )

    return {
        "enonce": enonce,
        "questions": [q.strip() for q in questions],
        "correct_answers": [a.strip() for a in correct_answers],
    }


def generate_steps_question(notion_nom: str, competences: list[dict]) -> dict | None:
    prompt = build_prompt(
        notion_nom=notion_nom,
        competences=competences,
        contexte=rag.context_for(competences),
    )

    return call_llm(prompt, notion_nom, parse_and_validate)


def generate_steps_test(
    notion_nom: str, competences_groupes: list[list[dict]]
) -> list[dict]:
    exercices = []

    for competences in competences_groupes:
        exercice = generate_steps_question(notion_nom, competences)

        if exercice is not None:
            exercice["competences_cibles"] = competences
            exercices.append(exercice)

    return exercices


def ask_exercice(index: int, total: int, ex: dict) -> tuple[int, int, list[str]]:
    print_question_header(index, total)
    print(f"\n📋 Énoncé :\n{ex['enonce']}\n")
    print(
        f"Cet exercice comporte {len(ex['questions'])} étape(s). "
        f"Répondez à chaque étape dans l'ordre.\n"
    )

    score_ex = 0
    total_ex = len(ex["questions"])
    first_error = None
    student_answers = []

    for i, (question, correct) in enumerate(
        zip(ex["questions"], ex["correct_answers"]), 1
    ):
        print(f"  {'─' * 44}")
        print(f"  Étape {i}/{total_ex} : {question}")

        user_answer = input("  Votre réponse : ").strip()
        student_answers.append(user_answer)

        if not user_answer:
            print(f"  ⚠ Réponse vide.")
            print(f"  Réponse attendue : {correct}")
            if first_error is None:
                first_error = i
            print()
            continue

        q_temp = {"question": question, "correct_answer": correct}
        correct_flag, feedback = evaluate_answer(q_temp, user_answer)

        if correct_flag:
            print("  ✅ Correct !")
            score_ex += 1
        else:
            print(f"  ❌ Incorrect. Réponse attendue : {correct}")
            if first_error is None:
                first_error = i

        if feedback:
            print(f"  💬 {feedback}")

        print()

    print(f"  {'═' * 44}")
    print(f"  Score : {score_ex}/{total_ex}")
    if first_error:
        print(
            f"  ⚠ Première erreur détectée à l'étape {first_error} — "
            f"c'est là que le raisonnement diverge."
        )
    else:
        print("  🏆 Toutes les étapes sont correctes !")
    print(f"  {'═' * 44}\n")

    return score_ex, total_ex, student_answers


def run_test(exercices: list[dict]) -> None:
    if not exercices:
        print("Aucun exercice disponible. Abandon.")
        return

    total_ex = len(exercices)
    score_total = 0
    max_total = 0

    for i, ex in enumerate(exercices, 1):
        score_ex, nb_etapes, _ = ask_exercice(i, total_ex, ex)
        score_total += score_ex
        max_total += nb_etapes

    display_score(score_total, max_total, "STEP BY STEP")


def main(notion: str = "dérivées", niveau: str = "intermédiaire", n: int = 2):
    exercices = generate_steps_test(notion=notion, niveau=niveau, n=n)
    run_test(exercices)


if __name__ == "__main__":
    main(notion="dérivées", niveau="intermédiaire", n=2)
