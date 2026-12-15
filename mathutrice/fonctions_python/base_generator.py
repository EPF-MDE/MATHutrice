import re
import json
import logging

from mathutrice.llm_client import client, MODEL


logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

MAX_RETRIES = 3


def clean_json(raw: str) -> str:
    return re.sub(r"```json|```", "", raw).strip()


def parse_json(raw: str) -> dict:
    cleaned = clean_json(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON invalide : {e} | Reçu : {len(cleaned)} caractères")

    if not isinstance(data, dict):
        raise ValueError("La réponse n'est pas un objet JSON.")

    return data


def call_llm(
    prompt: str, notion: str, parse_and_validate, post_process=None
) -> dict | None:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model=MODEL, messages=[{"role": "user", "content": prompt}]
            )
            raw = response.choices[0].message.content
            question = parse_and_validate(raw)

            if post_process:
                question = post_process(question)

            logger.info(f"Question prête (tentative {attempt}/{MAX_RETRIES})")
            return question

        except ValueError as e:
            logger.warning(f"Tentative {attempt}/{MAX_RETRIES} échouée — {e}")
            if attempt == MAX_RETRIES:
                logger.error(
                    f"Abandon après {MAX_RETRIES} tentatives pour notion='{notion}'"
                )
                return None


def generate_test(
    notion: str, niveau: str, n: int, fonction_generer_format_voulu
) -> list[dict]:
    questions = []
    logger.info(f"Génération de {n} questions | notion='{notion}' | niveau='{niveau}'")

    for i in range(n):
        logger.info(f"Question {i + 1}/{n}...")
        question = fonction_generer_format_voulu(notion, niveau)
        if question:
            questions.append(question)
        else:
            logger.warning(
                f"Question {i + 1} ignorée (échec après {MAX_RETRIES} tentatives)."
            )

    logger.info(f"{len(questions)}/{n} questions générées avec succès.")
    return questions


def display_score(score: int, total: int, format_label: str) -> None:
    print(f"\n{'═' * 50}")
    print(f"  RÉSULTAT FINAL — {format_label}")
    print(f"  {score}/{total} correctes")

    if total == 0:
        print("  Aucune question n'a pu être générée.")
        print(f"{'═' * 50}\n")
        return

    percentage = round(score / total * 100)
    print(f"  Score : {percentage}%  ", end="")

    if percentage == 100:
        print("🏆 Parfait !")
    elif percentage >= 70:
        print("👍 Bien joué !")
    elif percentage >= 50:
        print("📚 Continue tes révisions.")
    else:
        print("💪 Il faut retravailler cette notion.")

    print(f"{'═' * 50}\n")


def print_test_header(total: int, format_label: str) -> None:
    print(f"\n{'═' * 50}")
    print(f"  TEST {format_label} — {total} question(s)")
    print(f"{'═' * 50}")


def print_question_header(index: int, total: int, extra: str = "") -> None:
    print(f"\n{'─' * 50}")


import random


import random


def choisir_competence(notion: dict, type_exercice: str, niveau_eleve: str):
    ordre_niveaux = ["basique", "solide", "expert"]

    if type_exercice not in ["qcm", "qro", "sbs"]:
        raise ValueError("type_exercice doit être 'qcm', 'qro' ou 'sbs'.")

    if niveau_eleve not in ordre_niveaux:
        raise ValueError("niveau_eleve doit être 'basique', 'solide' ou 'expert'.")

    competences = notion["competences"]

    competences_niveau = [c for c in competences if c["niveau"] == niveau_eleve]

    if not competences_niveau:
        return [] if type_exercice == "sbs" else None

    nb_acquises = sum(1 for c in competences_niveau if c["score"] >= 0.8)

    proportion_acquises = nb_acquises / len(competences_niveau)

    niveau_index = ordre_niveaux.index(niveau_eleve)

    niveau_superieur = None
    if niveau_index + 1 < len(ordre_niveaux):
        niveau_superieur = ordre_niveaux[niveau_index + 1]

    niveau_inferieur = None
    if niveau_index - 1 >= 0:
        niveau_inferieur = ordre_niveaux[niveau_index - 1]

    niveaux_autorises = [niveau_eleve]

    if proportion_acquises >= 0.7:
        if niveau_superieur is not None:
            niveaux_autorises.append(niveau_superieur)

    else:
        if type_exercice == "sbs" and niveau_inferieur is not None:
            niveaux_autorises.append(niveau_inferieur)

    competences_candidates = [
        c for c in competences if c["niveau"] in niveaux_autorises and c["score"] < 1.0
    ]

    if type_exercice in ["qcm", "qro"]:
        return random.choice(competences_candidates) if competences_candidates else None

    if type_exercice == "sbs":
        return competences_candidates


question_format = {"type": "QCM", "niveau": "facile"}


def update_scores(REFERENTIEL, question_format, competences_dict):
    scoring_rules = {
        "QCM": {
            "facile": (0.2, -0.4),
            "intermediaire": (0.3, -0.3),
            "difficile": (0.4, -0.2),
        },
        "QRO": {
            "facile": (0.3, -0.4),
            "intermediaire": (0.4, -0.3),
            "difficile": (0.5, -0.2),
        },
        "SBS": {
            "facile": (0.4, -0.4),
            "intermediaire": (0.5, -0.3),
            "difficile": (0.6, -0.2),
        },
    }

    type_question = question_format["type"]
    niveau_question = question_format["niveau"]
    bonus, malus = scoring_rules[type_question][niveau_question]

    anciens_scores = {}
    for notion in REFERENTIEL.values():
        for competence in notion["competences"]:
            if competence["code"] in competences_dict:
                anciens_scores[competence["code"]] = round(competence["score"], 3)

    for notion in REFERENTIEL.values():
        for competence in notion["competences"]:
            code_competence = competence["code"]
            if code_competence in competences_dict:
                if competences_dict[code_competence] is True:
                    competence["score"] += bonus
                else:
                    competence["score"] += malus

    nouveaux_scores = {}
    for notion in REFERENTIEL.values():
        for competence in notion["competences"]:
            if competence["code"] in competences_dict:
                nouveaux_scores[competence["code"]] = round(competence["score"], 3)

    return REFERENTIEL, anciens_scores, nouveaux_scores
