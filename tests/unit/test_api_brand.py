"""API брендбука и объяснения графиков (для веб-интерфейса и скринкаста второго этапа)."""
from __future__ import annotations

import importlib
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BOOK = ROOT / "data" / "brandbooks" / "oblakopro"


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient
    import deckgen.api.app as appmod
    appmod = importlib.reload(appmod)            # пути WORK/BRANDS — из настроек теста (временная папка)
    return TestClient(appmod.app)


def _wait(client, job_id: str, timeout: float = 240) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "error"):
            return j
        time.sleep(0.5)
    raise TimeoutError(job_id)


def test_examples_and_upload(client):
    ex = client.get("/api/brands").json()
    assert {"example:oblakopro", "example:oblakopro_guideline.pdf", "example:oblakopro_figma_tokens.json"} <= {e["id"] for e in ex}
    view = client.get("/api/brands/example:oblakopro").json()
    assert view["colors"][0]["hex"] == "5B3DF5" and view["heading_font"] == "Golos Text" and len(view["logos"]) == 2
    files = [("files", ("tokens.json", (BOOK / "tokens.json").read_bytes(), "application/json")),
             ("files", ("знак.png", (BOOK / "logos" / "logo_light.png").read_bytes(), "image/png"))]
    up = client.post("/api/brands", files=files).json()
    assert up["colors"][0]["hex"] == "5B3DF5" and [x["variant"] for x in up["logos"]] == ["light"]
    logo = client.get("/" + up["logos"][0]["url"])
    assert logo.status_code == 200 and logo.content[:4] == b"\x89PNG"
    assert client.post("/api/brands", files=[("files", ("notes.docx", b"x", "application/octet-stream"))]).status_code == 400


def test_run_with_brand_explains_charts(client):
    tpl = next(t for t in client.get("/api/templates").json() if "VK Tech" in t["name"])
    fd = {"template_id": tpl["id"], "example": "stage2_cloud_review", "brand_id": "example:oblakopro",
          "brand_priority": "brand", "variants": "balanced"}
    job = _wait(client, client.post("/api/runs", data=fd).json()["job_id"])
    assert job["status"] == "done", job.get("error")
    run = client.get(f"/api/runs/{job['result']['run_id']}").json()
    assert run["brand"]["applied"] and run["brand"]["color_map"]["0077FF"] == "5B3DF5"
    viz = [s["viz"] for s in run["variants"]["balanced"]["slides"] if s["viz"]]
    assert len(viz) == 7 and all(v["options"] and v["task"] for v in viz)
    assert {v["options"][0]["chart"] for v in viz} >= {"гистограмма распределения", "диаграмма рассеяния"}
