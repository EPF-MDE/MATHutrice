from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

AT_ONCE = 12


def test_a_chat_answer_that_cannot_be_saved_gives_its_connection_back(
    browser, seeded, llm, engine, monkeypatch
):
    from mathutrice.llm_client import client

    answer = client.chat.completions.create

    def answer_then_lose_the_table(*args, **options):
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE message"))
        return answer(*args, **options)

    monkeypatch.setattr(client.chat.completions, "create", answer_then_lose_the_table)
    browser.post("/dev/login", data={"email": "alice@epf.fr"})

    with pytest.raises(DBAPIError) as failure:
        browser.post("/chat/stream", json={"message": "bonjour"})

    assert "INSERT INTO message" in failure.value.statement
    assert engine.pool.checkedout() == 0


def test_simultaneous_requests_use_one_connection_at_a_time(sign_in, engine):
    alice = sign_in("alice@epf.fr")
    in_use = []
    event.listen(engine, "checkout", lambda *_: in_use.append(engine.pool.checkedout()))
    together = Barrier(AT_ONCE)

    def open_the_home_page(_):
        together.wait()
        return alice.get("/").status_code

    with ThreadPoolExecutor(AT_ONCE) as pool:
        answers = list(pool.map(open_the_home_page, range(5 * AT_ONCE)))

    assert answers == [200] * 5 * AT_ONCE
    assert max(in_use) == 1
