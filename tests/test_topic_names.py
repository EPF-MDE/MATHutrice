import json
import re

import pytest
from sqlmodel import select

TITLE = "L'aire d'un disque"


@pytest.fixture
def topic(browser, db, seeded):
    from mathutrice import models

    notion = db.exec(select(models.Notion)).first()
    notion.title = TITLE
    db.add(notion)
    db.commit()
    browser.post("/dev/login", data={"email": "alice@epf.fr"})
    return notion.notion_id


@pytest.mark.parametrize("path", ["/", "/chat"])
def test_the_script_of_a_page_receives_the_plain_topic_name(browser, topic, path):
    page = browser.get(path).text

    name = re.search(rf'id: "{topic}", name: (.*?)(?:, icon.*)? }}', page)[1]

    assert json.loads(name) == TITLE


def test_the_topic_page_escapes_its_name_once(browser, topic):
    page = browser.get("/module", params={"id": str(topic)}).text

    assert 'id="moduleTitle">L&#39;aire d&#39;un disque</h1>' in page
