import random
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlmodel import select

from mathutrice import models
from mathutrice.auth import get_current_user
from mathutrice.database import Session, get_session
from mathutrice.fonctions_python.main import generate_mixed_test
from mathutrice.fonctions_python.session_generator import (
    build_notion_data_with_scores,
    generate_next_question,
    generate_positioning_session,
    get_competence_map_by_codes,
    init_progressions_for_user,
    is_first_session,
    masters_everything,
    persist_score_update,
    split_by_type,
    without_duplicates,
)
from mathutrice.fonctions_python.type_questions.qcm_generator import (
    generate_qcm_test,
)
from mathutrice.fonctions_python.type_questions.qro_generator import (
    evaluate_answer,
    generate_qro_test,
)
from mathutrice.lacune_evaluation.LLM_as_Evaluator import (
    diagnostiquer_depuis_competence,
)
from mathutrice.llm_client import complete, in_a_thread
from mathutrice.production_signals import report_caught_exception
from mathutrice.referentiel import REFERENTIEL
from mathutrice.templating import templates

router = APIRouter()


def answer_with_a_test(
    notion_data: dict, questions: list, n_questions_asked: int, **details
):
    numbers = {
        "n_questions": len(questions),
        "n_questions_asked": n_questions_asked,
    }
    if questions:
        return {"ok": True, **details, "questions": questions, **numbers}

    mastered = masters_everything(notion_data)
    if mastered:
        status = 409
        error = "Tu maîtrises déjà toutes les compétences de cette notion."
    else:
        status = 503
        error = "Aucune question n'a pu être préparée. Réessaie dans quelques minutes."

    content = {"ok": False, "error": error, "mastered": mastered, **numbers}
    return JSONResponse(status_code=status, content=content)


def get_referentiel():
    return REFERENTIEL


class SessionHistoryRequest(BaseModel):
    notion_key: str
    session_type: str
    score_total: int
    score_max: int
    type_stats: dict
    started_at: Optional[str] = None


class ResetRequest(BaseModel):
    notion_key: str


class SessionRequest(BaseModel):
    notion_key: str


class SubmitAnswerRequest(BaseModel):
    notion_key: str
    competences_dict: dict
    question_type: str
    question_niveau: str


class EvaluateQRORequest(BaseModel):
    question: str
    correct_answer: str
    user_answer: str


class FeedbackRequest(BaseModel):
    question: str
    correct_answer: str
    user_answer: str
    attempt: int
    competence: dict
    notion_nom: str
    notion_key: Optional[str] = None
    question_type: str


class NextTargetedRequest(BaseModel):
    notion_key: str
    competence_code: str


class TrainingStartedRequest(BaseModel):
    notion_key: str


class EvaluationRequest(BaseModel):
    notion_key: str
    n_questions: int = 10


@router.post("/session/reset")
async def reset_session_endpoint(
    request: Request,
    data: ResetRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    REFERENTIEL = get_referentiel()

    try:
        if data.notion_key not in REFERENTIEL:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "Notion inconnue"},
            )

        notion = session.exec(
            select(models.Notion).where(
                models.Notion.referentiel_key == data.notion_key
            )
        ).first()

        if not notion:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "Notion inconnue en BDD"},
            )

        codes = [
            comp["code"]
            for comp in REFERENTIEL[data.notion_key]["competences"]
        ]

        code_to_competence = get_competence_map_by_codes(codes, session)

        missing_codes = [
            code
            for code in codes
            if code not in code_to_competence
        ]

        if missing_codes:
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "error": "Compétences absentes en BDD",
                    "missing_codes": missing_codes,
                },
            )

        competence_ids = [
            competence.competence_id
            for competence in code_to_competence.values()
        ]

        rows = session.exec(
            select(models.Progression).where(
                models.Progression.sso_id == sso_id,
                models.Progression.competence_id.in_(competence_ids),
            )
        ).all()

        if len(rows) < len(competence_ids):
            init_progressions_for_user(sso_id, session)

            rows = session.exec(
                select(models.Progression).where(
                    models.Progression.sso_id == sso_id,
                    models.Progression.competence_id.in_(competence_ids),
                )
            ).all()

        now = datetime.utcnow()

        for prog in rows:
            prog.score = Decimal("0.50")
            prog.level = "moyen"
            prog.attempts_count = 0
            prog.updated_at = None
            session.add(prog)

        notion_prog = session.exec(
            select(models.NotionProgress).where(
                models.NotionProgress.sso_id == sso_id,
                models.NotionProgress.notion_id == notion.notion_id,
            )
        ).first()

        if notion_prog:
            notion_prog.training_started = False
            notion_prog.updated_at = now
            session.add(notion_prog)

        session.commit()

        return {
            "ok": True,
            "reset_count": len(rows),
            "notion_key": data.notion_key,
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.get("/session", response_class=HTMLResponse)
async def session_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    return templates.TemplateResponse("session.html", {"request": request})


@router.get("/session/check")
async def check_session(
    request: Request,
    notion_key: str,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    notion = session.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == notion_key
        )
    ).first()

    if not notion:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        first = is_first_session(notion_key, sso_id, session)
    except ValueError as e:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": str(e)},
        )

    notion_prog = session.exec(
        select(models.NotionProgress).where(
            models.NotionProgress.sso_id == sso_id,
            models.NotionProgress.notion_id == notion.notion_id,
        )
    ).first()

    training_started = notion_prog.training_started if notion_prog else False

    return {
        "ok": True,
        "first_session": first,
        "training_started": training_started,
    }


@router.post("/session/positioning")
async def positioning_endpoint(
    request: Request,
    data: SessionRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    try:
        notion_data = build_notion_data_with_scores(data.notion_key, sso_id, session)
        session.close()
        result = await in_a_thread(
            generate_positioning_session, data.notion_key, notion_data
        )

        return answer_with_a_test(notion_data, **result)

    except ValueError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.post("/session/next")
async def next_question_endpoint(
    request: Request,
    data: SessionRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    try:
        notion_data = build_notion_data_with_scores(data.notion_key, sso_id, session)
        session.close()
        result = await in_a_thread(
            generate_next_question, data.notion_key, notion_data
        )
        return {"ok": True, **result}

    except ValueError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.post("/session/submit")
async def submit_answer_endpoint(
    request: Request,
    data: SubmitAnswerRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    try:
        result = persist_score_update(
            sso_id=sso_id,
            competences_dict=data.competences_dict,
            question_type=data.question_type,
            question_niveau=data.question_niveau,
            db=session,
        )

        return {"ok": True, "new_scores": result}

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.get("/session/scores")
async def get_scores_endpoint(
    request: Request,
    notion_key: str,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    REFERENTIEL = get_referentiel()

    if notion_key not in REFERENTIEL:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        notion_data = build_notion_data_with_scores(notion_key, sso_id, session)

        competences = []

        for comp in notion_data["competences"]:
            score = float(comp.get("score", 0.5))

            competences.append(
                {
                    "code": comp.get("code"),
                    "nom": comp.get("nom") or comp.get("title") or comp.get("code"),
                    "niveau": comp.get("niveau", "basique"),
                    "score": round(score, 2),
                    "score_pct": round(score * 100),
                }
            )

        global_score = (
            sum(c["score"] for c in competences) / len(competences)
            if competences
            else 0.0
        )

        return {
            "ok": True,
            "notion_key": notion_key,
            "notion_nom": notion_data.get("notion_nom", notion_key),
            "global_score": round(global_score, 2),
            "global_score_pct": round(global_score * 100),
            "competences": competences,
        }

    except Exception as e:
        report_caught_exception(e)

        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.post("/session/history")
async def save_session_history_endpoint(
    request: Request,
    data: SessionHistoryRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    notion = session.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == data.notion_key
        )
    ).first()

    if not notion:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        total = max(0, int(data.score_max or 0))
        correct = max(0, int(data.score_total or 0))

        score_pct = Decimal("0.00")

        if total > 0:
            score_pct = Decimal(str(round((correct / total) * 100, 2)))

        qcm = data.type_stats.get("qcm", [0, 0])
        qro = data.type_stats.get("qro", [0, 0])
        sbs = data.type_stats.get("sbs", [0, 0])

        started_at = None

        if data.started_at:
            try:
                started_at = datetime.fromisoformat(
                    data.started_at.replace("Z", "+00:00")
                ).replace(tzinfo=None)
            except Exception:
                started_at = None

        row = models.SessionHistory(
            session_history_id=uuid.uuid4(),
            sso_id=sso_id,
            notion_id=notion.notion_id,
            session_type=data.session_type,
            score=score_pct,
            correct_count=correct,
            total_count=total,
            qcm_correct=int(qcm[0] or 0),
            qcm_total=int(qcm[1] or 0),
            qro_correct=int(qro[0] or 0),
            qro_total=int(qro[1] or 0),
            sbs_correct=int(sbs[0] or 0),
            sbs_total=int(sbs[1] or 0),
            started_at=started_at,
            ended_at=datetime.utcnow(),
        )

        session.add(row)
        session.commit()

        return {
            "ok": True,
            "session_history_id": str(row.session_history_id),
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.get("/session/history")
async def get_session_history_endpoint(
    request: Request,
    notion_key: str,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    notion = session.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == notion_key
        )
    ).first()

    if not notion:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        rows = session.exec(
            select(models.SessionHistory)
            .where(
                models.SessionHistory.sso_id == sso_id,
                models.SessionHistory.notion_id == notion.notion_id,
            )
            .order_by(models.SessionHistory.ended_at.desc())
        ).all()

        history = []

        for row in rows[:8]:
            history.append(
                {
                    "type": row.session_type,
                    "date": row.ended_at.strftime("%d/%m/%Y %H:%M"),
                    "notion": notion.title,
                    "score_pct": round(float(row.score)),
                    "score": row.correct_count,
                    "total": row.total_count,
                    "qcm": [row.qcm_correct, row.qcm_total],
                    "qro": [row.qro_correct, row.qro_total],
                    "sbs": [row.sbs_correct, row.sbs_total],
                }
            )

        return {
            "ok": True,
            "history": history,
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.post("/session/evaluate_qro")
async def evaluate_qro_endpoint(
    request: Request,
    data: EvaluateQRORequest,
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    try:
        q = {
            "question": data.question,
            "correct_answer": data.correct_answer,
        }

        correct, feedback = await in_a_thread(
            evaluate_answer, q, data.user_answer
        )

        return {
            "ok": True,
            "correct": correct,
            "feedback": feedback,
        }

    except Exception as e:
        report_caught_exception(e)

        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.post("/session/feedback")
async def feedback_endpoint(
    request: Request,
    data: FeedbackRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    try:
        instructions = {
            1: "Donne un indice court et orientant (2 phrases max). Ne donne pas la methode, juste une piste de reflexion.",
            2: "Explique la methode a suivre sans donner le resultat. Rappelle la definition ou la regle cle. 3-4 phrases.",
            3: "Donne une explication complete avec la formule ou la regle exacte. C'est la derniere chance. 4-5 phrases.",
        }

        instruction = instructions[min(data.attempt, 3)]

        prompt = (
            "Tu es un tuteur de mathematiques pour etudiants de premiere annee.\n"
            f"Tentative {data.attempt}/3.\n\n"
            f"Question : {data.question}\n"
            f"Reponse eleve : {data.user_answer}\n"
            "Competence : "
            + data.competence.get("nom", "")
            + " niveau "
            + data.competence.get("niveau", "")
            + "\n\n"
            "Consigne : "
            + instruction
            + "\n"
            "Ne donne JAMAIS la bonne reponse. Utilise le tu. Sois concis. Pas de JSON ni balises.\n"
        )

        feedback = (await in_a_thread(complete, prompt)).strip()

        cross_module_reco = None

        if data.attempt >= 2 and data.notion_key:
            try:
                REFERENTIEL = get_referentiel()

                sso_id = session.exec(
                    select(models.User.sso_id).where(
                        models.User.email == user["email"]
                    )
                ).first()

                if not sso_id:
                    return JSONResponse(
                        status_code=404,
                        content={"detail": "Utilisateur introuvable"},
                    )

                source_notion = session.exec(
                    select(models.Notion).where(
                        models.Notion.referentiel_key == data.notion_key
                    )
                ).first()

                if not source_notion:
                    return JSONResponse(
                        status_code=400,
                        content={"ok": False, "error": "Notion source inconnue"},
                    )

                session.close()

                result_diag = await in_a_thread(
                    diagnostiquer_depuis_competence,
                    notion=data.notion_nom,
                    niveau=data.competence.get("niveau", "basique"),
                    enonce=data.question,
                    reponse_correcte=data.correct_answer,
                    reponse_etudiant=data.user_answer,
                    competence_cible=data.competence,
                    nb_tentatives=data.attempt,
                )

                diag = result_diag.get("diagnostic", {}).get("diagnostic", {})
                lacunaires = diag.get("competences_lacunaires", [])

                notion_codes_courants = [
                    c["code"]
                    for c in REFERENTIEL.get(data.notion_key, {}).get("competences", [])
                ]

                for lac in lacunaires:
                    lacune_code = lac.get("code")

                    if not lacune_code:
                        continue

                    if (
                        lac.get("source") == "detectee_passe2"
                        and lacune_code not in notion_codes_courants
                    ):
                        notion_trouvee_key = None
                        notion_trouvee_nom = None

                        for nkey, ndata in REFERENTIEL.items():
                            if nkey == data.notion_key:
                                continue

                            for comp in ndata["competences"]:
                                if comp["code"] == lacune_code:
                                    notion_trouvee_key = nkey
                                    notion_trouvee_nom = ndata["notion_nom"]
                                    break

                            if notion_trouvee_key:
                                break

                        if not notion_trouvee_key:
                            continue

                        lacunaire_notion = session.exec(
                            select(models.Notion).where(
                                models.Notion.referentiel_key == notion_trouvee_key
                            )
                        ).first()

                        if not lacunaire_notion:
                            print(
                                "[RECO] Notion lacunaire introuvable en BDD :",
                                notion_trouvee_key,
                            )
                            continue

                        existing = session.exec(
                            select(models.ModuleRecommendation).where(
                                models.ModuleRecommendation.sso_id == sso_id,
                                models.ModuleRecommendation.notion_source_id
                                == source_notion.notion_id,
                                models.ModuleRecommendation.notion_lacunaire_id
                                == lacunaire_notion.notion_id,
                            )
                        ).first()

                        now = datetime.utcnow()

                        if existing:
                            existing.count += 1
                            existing.updated_at = now
                            session.add(existing)
                            reco_count = existing.count

                        else:
                            new_reco = models.ModuleRecommendation(
                                recommendation_id=uuid.uuid4(),
                                sso_id=sso_id,
                                notion_source_id=source_notion.notion_id,
                                notion_lacunaire_id=lacunaire_notion.notion_id,
                                notion_lacunaire_nom=notion_trouvee_nom,
                                count=1,
                                updated_at=now,
                            )

                            session.add(new_reco)
                            reco_count = 1

                        session.commit()

                        cross_module_reco = {
                            "notion_id": str(lacunaire_notion.notion_id),
                            "notion_key": notion_trouvee_key,
                            "notion_nom": notion_trouvee_nom,
                            "count": reco_count,
                        }

                        break

            except Exception as reco_err:
                report_caught_exception(reco_err)

        return {
            "ok": True,
            "feedback": feedback,
            "can_retry": data.attempt < 3,
            "cross_module_reco": cross_module_reco,
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.post("/session/next_targeted")
async def next_targeted_endpoint(
    request: Request,
    data: NextTargetedRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    REFERENTIEL = get_referentiel()

    try:
        if data.notion_key not in REFERENTIEL:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "Notion inconnue"},
            )

        notion_data = build_notion_data_with_scores(data.notion_key, sso_id, session)
        notion_nom = notion_data["notion_nom"]

        comp = next(
            (
                c
                for c in notion_data["competences"]
                if c["code"] == data.competence_code
            ),
            None,
        )

        if not comp:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "Compétence inconnue"},
            )

        session.close()

        qtype = random.choice(["qcm", "qro"])

        if qtype == "qcm":
            questions = await in_a_thread(generate_qcm_test, notion_nom, [comp])

            if not questions:
                return JSONResponse(
                    status_code=500,
                    content={"ok": False, "error": "Aucune QCM générée"},
                )

            question = questions[0]
            question["type"] = "qcm"

        else:
            questions = await in_a_thread(generate_qro_test, notion_nom, [comp])

            if not questions:
                return JSONResponse(
                    status_code=500,
                    content={"ok": False, "error": "Aucune QRO générée"},
                )

            question = questions[0]
            question["type"] = "qro"

        question["notion_nom"] = notion_nom
        question["niveau"] = comp.get("niveau", "basique")

        return {
            "ok": True,
            "questions": [question],
            "notion_nom": notion_nom,
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.post("/session/training_started")
async def mark_training_started(
    request: Request,
    data: TrainingStartedRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    notion = session.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == data.notion_key
        )
    ).first()

    if not notion:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        existing = session.exec(
            select(models.NotionProgress).where(
                models.NotionProgress.sso_id == sso_id,
                models.NotionProgress.notion_id == notion.notion_id,
            )
        ).first()

        now = datetime.utcnow()

        if existing:
            existing.training_started = True
            existing.updated_at = now
            session.add(existing)

        else:
            session.add(
                models.NotionProgress(
                    progress_id=uuid.uuid4(),
                    sso_id=sso_id,
                    notion_id=notion.notion_id,
                    training_started=True,
                    updated_at=now,
                )
            )

        session.commit()

        return {"ok": True}

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )


@router.post("/session/evaluation")
async def evaluation_endpoint(
    request: Request,
    data: EvaluationRequest,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    try:
        n = max(5, min(20, data.n_questions))

        n_bas = max(1, round(n * 0.2))
        n_sol = max(1, round(n * 0.5))
        n_exp = max(1, n - n_bas - n_sol)

        notion_data = build_notion_data_with_scores(data.notion_key, sso_id, session)
        session.close()

        questions = []
        for niveau, total in (("basique", n_bas), ("solide", n_sol), ("expert", n_exp)):
            n_qcm, n_qro, n_steps = split_by_type(total)
            questions += await in_a_thread(
                generate_mixed_test,
                notion=data.notion_key,
                niveau=niveau,
                n_qcm=n_qcm,
                n_qro=n_qro,
                n_steps=n_steps,
                notion_data_override=notion_data,
            )

        questions = without_duplicates(questions)
        random.shuffle(questions)

        return answer_with_a_test(
            notion_data, questions, n, notion_nom=notion_data["notion_nom"]
        )

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.get("/session/recommendations")
async def get_recommendations_endpoint(
    request: Request,
    notion_key: str,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    source_notion = session.exec(
        select(models.Notion).where(
            models.Notion.referentiel_key == notion_key
        )
    ).first()

    if not source_notion:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Notion inconnue"},
        )

    try:
        rows = session.exec(
            select(models.ModuleRecommendation)
            .where(
                models.ModuleRecommendation.sso_id == sso_id,
                models.ModuleRecommendation.notion_source_id == source_notion.notion_id,
                models.ModuleRecommendation.count >= 2,
            )
            .order_by(models.ModuleRecommendation.count.desc())
        ).all()

        recommendations = []

        for reco in rows:
            lacunaire_notion = session.exec(
                select(models.Notion).where(
                    models.Notion.notion_id == reco.notion_lacunaire_id
                )
            ).first()

            if not lacunaire_notion:
                continue

            recommendations.append(
                {
                    "notion_id": str(lacunaire_notion.notion_id),
                    "notion_key": lacunaire_notion.referentiel_key,
                    "notion_nom": reco.notion_lacunaire_nom,
                    "title": lacunaire_notion.title,
                    "description": lacunaire_notion.description,
                    "count": reco.count,
                }
            )

        return {
            "ok": True,
            "recommendations": recommendations,
        }

    except Exception as e:
        report_caught_exception(e)
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": str(e)},
        )
