"""JsonStore senza finestra "file assente" (incidente 03/12/2026).

Tre riavvii di needrestart in 30 s: il secondo processo e' stato ucciso fra
lo spostamento di `_pending_jobs.json` sul .bak e la scrittura del nuovo; il
boot seguente ha ricreato lo store vuoto e 36 job batch non sono ripartiti.
"""
import json

import pytest

import community_store
import pending_jobs


def _store(tmp_path, name="s.json"):
    community_store.init(tmp_path)
    return community_store.JsonStore(name)


def test_un_kill_durante_la_scrittura_lascia_il_file(tmp_path, monkeypatch):
    s = _store(tmp_path)
    s.add({"msg": "uno"})

    def _ucciso(*a, **k):
        raise SystemExit("SIGTERM")

    monkeypatch.setattr(community_store, "atomic_write_json", _ucciso)
    with pytest.raises(SystemExit):
        s.add({"msg": "due"})
    data = json.loads(s.path.read_text(encoding="utf-8"))
    assert [it["msg"] for it in data["items"]] == ["uno"]


def test_file_assente_si_riparte_dal_bak(tmp_path):
    s = _store(tmp_path)
    s.add({"msg": "uno"})
    s.add({"msg": "due"})
    s.path.unlink()
    s2 = community_store.JsonStore("s.json")
    assert [it["msg"] for it in s2.all()] == ["uno"]


def test_bak_illeggibile_store_vuoto(tmp_path):
    community_store.init(tmp_path)
    (tmp_path / "s.json.bak").write_text("{rotto", encoding="utf-8")
    s = community_store.JsonStore("s.json")
    assert s.all() == []


def test_il_ripristino_non_tocca_il_bak(tmp_path):
    s = _store(tmp_path)
    s.add({"msg": "uno"})
    s.add({"msg": "due"})
    bak_prima = s.bak.read_bytes()
    s.path.unlink()
    community_store.JsonStore("s.json")
    assert s.bak.read_bytes() == bak_prima


def test_orfani_sopravvivono_al_kill_e_al_boot(tmp_path, monkeypatch):
    community_store.init(tmp_path)
    pending_jobs.init()
    pending_jobs.register("J1", "generate", {"notify_email": "a@x.it"})
    pending_jobs.register("J2", "optimize", {"notify_email": "b@x.it"})

    real = community_store.atomic_write_json

    def _ucciso(*a, **k):
        raise SystemExit("SIGTERM")

    monkeypatch.setattr(community_store, "atomic_write_json", _ucciso)
    with pytest.raises(SystemExit):
        pending_jobs.mark_running("J1")
    monkeypatch.setattr(community_store, "atomic_write_json", real)

    pending_jobs.init()  # boot successivo
    assert {r["id"] for r in pending_jobs.orphans()} == {"J1", "J2"}
