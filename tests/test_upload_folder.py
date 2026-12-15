import pytest


@pytest.mark.parametrize(
    "email, name, stored",
    [
        ("prof@epf.fr", "cours.pdf", "prof_at_epf.fr__cours.pdf"),
        ("../prof@epf.fr", "cours.pdf", ".._prof_at_epf.fr__cours.pdf"),
        ("prof@epf.fr", "/../../cours.pdf", "prof_at_epf.fr___.._.._cours.pdf"),
        ("prof@epf.fr", "..\\cours.pdf", "prof_at_epf.fr__.._cours.pdf"),
    ],
)
def test_an_uploaded_pdf_lands_in_the_upload_folder_and_is_listed(
    browser, tmp_path, monkeypatch, email, name, stored
):
    from mathutrice import settings

    folder = tmp_path / "parent" / "pdf"
    folder.mkdir(parents=True)
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(folder))
    browser.raise_server_exceptions = False
    browser.post("/dev/login", data={"email": email, "role": "teacher"})

    sent = browser.post("/upload/pdf", files={"files": (name, b"%PDF", "application/pdf")})

    assert sent.status_code == 200
    assert [path.name for path in folder.parent.rglob("*.pdf")] == [stored]
    assert (folder / stored).read_bytes() == b"%PDF"
    listed = browser.get("/upload/list").json()["files"]
    assert [file["name"] for file in listed] == [stored.split("__", 1)[1]]
