import copy
import random
from decimal import Decimal
from datetime import datetime, UTC
import uuid
from uuid import UUID
from sqlmodel import Session, select

from mathutrice import models
from mathutrice.fonctions_python.base_generator import update_scores
from mathutrice.fonctions_python.main import (
    generate_mixed_test,
    generate_exercise_randomly,
)
from mathutrice.referentiel import REFERENTIEL




def get_competence_map_by_codes(codes: list[str], db: Session) -> dict[str, models.Competence]:
    if not codes:
        return {}

    rows = db.exec(
        select(models.Competence).where(
            models.Competence.referentiel_code.in_(codes)
        )
    ).all()

    return {row.referentiel_code: row for row in rows}


def get_notion_by_referentiel_key(referentiel_key: str, db: Session) -> models.Notion | None:
    return db.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == referentiel_key
        )
    ).first()


def deduire_niveau_eleve(notion_data: dict) -> str:
    def moyenne_niveau(niveau: str) -> float:
        comps = [c for c in notion_data["competences"] if c["niveau"] == niveau]
        if not comps:
            return 1.0
        return sum(c["score"] for c in comps) / len(comps)

    if moyenne_niveau("basique") < 0.7:
        return "basique"
    if moyenne_niveau("solide") < 0.7:
        return "solide"
    return "expert"


def build_notion_data_with_scores(
    notion_key: str,
    sso_id: UUID,
    db: Session,
) -> dict:
    if notion_key not in REFERENTIEL:
        raise ValueError(f"Notion inconnue : {notion_key}")

    notion_data = copy.deepcopy(REFERENTIEL[notion_key])
    codes = [c["code"] for c in notion_data["competences"]]

    code_to_competence = get_competence_map_by_codes(codes, db)
    competence_ids = [comp.competence_id for comp in code_to_competence.values()]

    if not competence_ids:
        for comp in notion_data["competences"]:
            comp["score"] = 0.5
        return notion_data

    rows = db.exec(
        select(models.Progression).where(
            models.Progression.sso_id == sso_id,
            models.Progression.competence_id.in_(competence_ids),
        )
    ).all()

    id_to_code = {
        comp.competence_id: code
        for code, comp in code_to_competence.items()
    }

    scores_db = {
        id_to_code[row.competence_id]: float(row.score)
        for row in rows
        if row.competence_id in id_to_code
    }

    for comp in notion_data["competences"]:
        comp["score"] = scores_db.get(comp["code"], 0.5)

    return notion_data


def is_first_session(notion_key: str, sso_id: UUID, db: Session) -> bool:
    if notion_key not in REFERENTIEL:
        raise ValueError(f"Notion inconnue : {notion_key}")

    codes = [c["code"] for c in REFERENTIEL[notion_key]["competences"]]

    code_to_competence = get_competence_map_by_codes(codes, db)
    competence_ids = [comp.competence_id for comp in code_to_competence.values()]

    if not competence_ids:
        return True

    attempted = db.exec(
        select(models.Progression).where(
            models.Progression.sso_id == sso_id,
            models.Progression.competence_id.in_(competence_ids),
            models.Progression.attempts_count > 0,
        )
    ).first()

    return attempted is None


def init_progressions_for_user(sso_id: UUID, db: Session) -> None:
    for notion_key, notion_data in REFERENTIEL.items():
        codes = [c["code"] for c in notion_data["competences"]]
        code_to_competence = get_competence_map_by_codes(codes, db)

        for comp in notion_data["competences"]:
            competence = code_to_competence.get(comp["code"])

            if not competence:
                print(f"[INIT PROGRESSION] Compétence introuvable en BDD : {comp['code']}")
                continue

            existing = db.exec(
                select(models.Progression).where(
                    models.Progression.sso_id == sso_id,
                    models.Progression.competence_id == competence.competence_id,
                )
            ).first()

            if existing:
                continue

            prog = models.Progression(
                progression_id=uuid.uuid4(),
                score=Decimal("0.50"),
                updated_at=None,
                level="moyen",
                attempts_count=0,
                competence_id=competence.competence_id,
                sso_id=sso_id,
            )
            db.add(prog)

    db.commit()


def persist_score_update(
    sso_id: UUID,
    competences_dict: dict,
    question_type: str,
    question_niveau: str,
    db: Session,
) -> dict:
    local_ref = copy.deepcopy(REFERENTIEL)

    codes = list(competences_dict.keys())

    code_to_competence = get_competence_map_by_codes(codes, db)

    competence_ids = [
        competence.competence_id
        for competence in code_to_competence.values()
    ]

    rows = db.exec(
        select(models.Progression).where(
            models.Progression.sso_id == sso_id,
            models.Progression.competence_id.in_(competence_ids),
        )
    ).all()

    id_to_code = {
        competence.competence_id: code
        for code, competence in code_to_competence.items()
    }

    scores_db = {
        id_to_code[row.competence_id]: float(row.score)
        for row in rows
        if row.competence_id in id_to_code
    }

    for notion_data in local_ref.values():
        for comp in notion_data["competences"]:
            if comp["code"] in scores_db:
                comp["score"] = scores_db[comp["code"]]

    niveau_map = {
        "basique": "facile",
        "solide": "intermediaire",
        "expert": "difficile",
    }

    q_niveau = niveau_map.get(question_niveau, "intermediaire")

    question_format = {
        "type": question_type.upper(),
        "niveau": q_niveau,
    }

    updated_ref, _, nouveaux_scores = update_scores(
        local_ref,
        question_format,
        competences_dict,
    )

    now = datetime.now(UTC).replace(tzinfo=None)

    for code, new_score in nouveaux_scores.items():
        competence = code_to_competence.get(code)

        if not competence:
            print(f"[SCORE UPDATE] Compétence introuvable en BDD : {code}")
            continue

        clamped = max(0.0, min(1.0, new_score))

        if clamped < 0.4:
            level = "faible"
        elif clamped < 0.75:
            level = "moyen"
        else:
            level = "avance"

        prog = db.exec(
            select(models.Progression).where(
                models.Progression.sso_id == sso_id,
                models.Progression.competence_id == competence.competence_id,
            )
        ).first()

        if prog:
            prog.score = Decimal(str(round(clamped, 2)))
            prog.level = level
            prog.updated_at = now
            prog.attempts_count += 1
            db.add(prog)
        else:
            prog = models.Progression(
                progression_id=uuid.uuid4(),
                score=Decimal(str(round(clamped, 2))),
                updated_at=now,
                level=level,
                attempts_count=1,
                competence_id=competence.competence_id,
                sso_id=sso_id,
            )
            db.add(prog)

    db.commit()

    return {
        code: max(0.0, min(1.0, score))
        for code, score in nouveaux_scores.items()
    }


def without_duplicates(questions: list[dict]) -> list[dict]:
    unique_questions = {}
    for question in questions:
        one = question.get("competence_cible")
        competences = [one] if one else question.get("competences_cibles", [])
        codes = frozenset(competence["code"] for competence in competences)
        unique_questions.setdefault((question["type"], codes), question)
    return list(unique_questions.values())


POSITIONING_SPLIT = {"basique": (1, 1, 1), "solide": (2, 2, 1), "expert": (1, 1, 0)}


def split_by_type(total: int) -> tuple[int, int, int]:
    qcm = max(1, round(total * 0.5))
    qro = min(total - qcm, max(1, round(total * 0.3)))
    return qcm, qro, total - qcm - qro


def masters_everything(notion_data: dict) -> bool:
    return all(c["score"] >= 1.0 for c in notion_data["competences"])


def generate_positioning_session(notion_key: str, notion_data: dict) -> dict:
    notion_nom = notion_data["notion_nom"]
    questions = []

    for niveau, (n_qcm, n_qro, n_steps) in POSITIONING_SPLIT.items():
        questions += generate_mixed_test(
            notion=notion_key,
            niveau=niveau,
            n_qcm=n_qcm,
            n_qro=n_qro,
            n_steps=n_steps,
            notion_data_override=notion_data,
        )

    questions = without_duplicates(questions)
    random.shuffle(questions)

    return {
        "session_type": "positionnement",
        "notion_nom": notion_nom,
        "notion_key": notion_key,
        "niveau_eleve": "mixte",
        "questions": questions,
        "n_questions_asked": sum(map(sum, POSITIONING_SPLIT.values())),
    }


def generate_next_question(notion_key: str, notion_data: dict) -> dict:
    niveau_eleve = deduire_niveau_eleve(notion_data)

    local_ref = copy.deepcopy(REFERENTIEL)
    local_ref[notion_key] = notion_data

    questions = generate_exercise_randomly(local_ref, niveau_eleve, notion_key)

    return {
        "session_type": "entrainement",
        "notion_nom": notion_data["notion_nom"],
        "notion_key": notion_key,
        "niveau_eleve": niveau_eleve,
        "questions": questions,
    }
