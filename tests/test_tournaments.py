from fastapi.testclient import TestClient

from app.main import app


def test_public_play_persists_first_completed_bracket(tmp_path, monkeypatch):
    monkeypatch.setenv("TOU_TOURNAMENT_DB", str(tmp_path / "tournaments.db"))
    creator = TestClient(app)
    guest = TestClient(app)
    prefix = "/api/v1/tournaments"
    candidates = [
        {"id": key, "name": key, "image": f"https://example.com/{key}.jpg", "price": "1000"}
        for key in "abcde"
    ]

    created = creator.post(prefix, json={"candidates": candidates})
    assert created.status_code == 201
    location = f"{prefix}/{created.json()['id']}"
    assert creator.get(f"{location}/status").json() == {"winnerId": None}
    assert guest.get(location).json()["candidates"] == candidates

    assert guest.post(f"{location}/finish", json={"choices": ["e", "c", "c", "e"]}).status_code == 422
    assert guest.post(f"{location}/finish", json={"choices": ["a"]}).status_code == 422
    assert guest.post(f"{location}/finish", json={"choices": ["b", "d", "d", "e"]}).json() == {
        "winnerId": "e", "firstWinnerId": "e",
    }
    assert guest.post(f"{location}/finish", json={"choices": ["a", "c", "a", "a"]}).json() == {
        "winnerId": "a", "firstWinnerId": "e",
    }
    assert creator.get(location).json()["winnerId"] == "e"
    assert creator.get(f"{location}/status").json() == {"winnerId": "e"}


def test_tournament_rejects_invalid_candidates_and_missing_links(tmp_path, monkeypatch):
    monkeypatch.setenv("TOU_TOURNAMENT_DB", str(tmp_path / "tournaments.db"))
    client = TestClient(app)
    prefix = "/api/v1/tournaments"
    first = {"id": "a", "name": "A"}
    assert client.post(prefix, json={"candidates": [first]}).status_code == 422
    assert client.post(prefix, json={"candidates": [first, first]}).status_code == 422
    for image in ("javascript:alert(1)", "data:image/svg+xml;base64,AAAA", "data:image/png;base64,A==="):
        assert client.post(prefix, json={"candidates": [
            first, {"id": "b", "name": "B", "image": image},
        ]}).status_code == 422
    assert client.get(f"{prefix}/missing").status_code == 404
