import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select


@pytest.fixture
def signed_in(app, browser):
    def sign_in(email):
        visitor = TestClient(app.app, follow_redirects=False)
        visitor.post("/dev/login", data={"email": email})
        return visitor

    return sign_in


@pytest.fixture
def alice(signed_in):
    return signed_in("alice@epf.fr")


@pytest.fixture
def bob(signed_in):
    return signed_in("bob@epf.fr")


@pytest.fixture
def rows(db):
    from mathutrice import models

    def read():
        db.expire_all()
        conversations = db.exec(select(models.Conversation)).all()
        messages = db.exec(
            select(models.Message).order_by(models.Message.sent_at)
        ).all()
        return len(conversations), [m.content for m in messages]

    return read


def say(visitor, message, conversation_id=None):
    return visitor.post(
        "/chat/stream",
        json={"message": message, "conversation_id": conversation_id},
    )


def started_by(visitor, message="le secret d'Alice"):
    return re.search(r"\[CONV_ID:(.*?)\]", say(visitor, message).text)[1]


def test_the_owner_reopens_their_conversation(alice, llm):
    conversation_id = started_by(alice, "bonjour")

    response = alice.get(f"/conversations/{conversation_id}")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "conversation": {"id": conversation_id, "title": "bonjour"},
        "messages": [
            {"role": "user", "content": "bonjour"},
            {"role": "assistant", "content": "réponse"},
        ],
    }


def test_the_owner_continues_their_conversation(alice, llm, rows):
    conversation_id = started_by(alice, "bonjour")

    response = say(alice, "et ensuite ?", conversation_id)

    assert response.status_code == 200
    assert f"[CONV_ID:{conversation_id}]" in response.text
    assert rows() == (1, ["bonjour", "réponse", "et ensuite ?", "réponse"])
    assert [m["content"] for m in llm[-1][1:]] == [
        "bonjour",
        "réponse",
        "et ensuite ?",
    ]


@pytest.fixture(params=["someone else's", "unknown", "not a UUID"])
def refused_id(request, alice, llm):
    theirs = started_by(alice)
    llm.clear()
    return {
        "someone else's": theirs,
        "unknown": str(uuid4()),
        "not a UUID": "not-a-uuid",
    }[request.param]


def test_a_conversation_that_is_not_theirs_is_not_shown(bob, refused_id):
    response = bob.get(f"/conversations/{refused_id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation introuvable"}


def test_a_conversation_that_is_not_theirs_is_not_continued(
    bob, refused_id, llm, rows
):
    before = rows()

    response = say(bob, "répète tout", refused_id)

    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation introuvable"}
    assert rows() == before
    assert llm == []
