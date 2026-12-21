"""/admin/api/job/<id>/generation: dati di generazione per la scheda del
catalogo gratuito (spec catalogo §8.2), solo campi ammessi e solo admin."""
import audiobook_app


def test_generation_solo_admin_e_solo_campi_ammessi(monkeypatch):
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    jid = "gen-job-1"
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[jid] = {
            "status": "done", "voice": "gemini:flash38:Sulafat", "ai_optimized": True,
            "gemini_resplit_chunks": 9, "gemini_edge_fallback_chunks": 0,
            "catalog_intro": {"key": "it", "voice": "gemini:flash38:Sulafat",
                              "sha256": "a" * 64, "gain_db": 0.2},
            "gemini_actual": {"backends": {"apikey-batch": 271, "apikey": 9}},
            "email": "lettore@example.com", "client_id": "cid-1", "payment_token": "PAY-1",
        }
    try:
        c = audiobook_app.app.test_client()
        assert c.get(f"/admin/api/job/{jid}/generation").status_code == 401
        r = c.get(f"/admin/api/job/{jid}/generation", headers={"X-Admin-Token": "segreto"})
        assert r.status_code == 200
        d = r.get_json()
        assert d["gemini_resplit_chunks"] == 9 and d["catalog_intro"]["key"] == "it"
        assert d["gemini_actual"]["backends"]["apikey"] == 9
        assert not {"email", "client_id", "payment_token"} & set(d)
        assert c.get("/admin/api/job/nessuno/generation",
                     headers={"X-Admin-Token": "segreto"}).status_code == 404
    finally:
        with audiobook_app._jobs_lock:
            audiobook_app.jobs.pop(jid, None)


class _Ch:
    def __init__(self, index, text):
        self.index, self.text, self.title = index, text, f"Capitolo {index}"


class _Info:
    language = "it"

    def __init__(self, chapters):
        self.chapters = chapters


def test_stima_del_fornitore_per_la_console(monkeypatch):
    """/admin/api/estimate: costo del fornitore per voce e per l'ottimizzazione
    AI (media dell'audit), mai listino ne' prezzo all'utente (spec console §7)."""
    import routes_admin_jobs
    import tts_engines
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    calls = []

    def fake_estimate(engine, chapters, voice=None, language=None, **kw):
        calls.append((engine, [c.index for c in chapters], language))
        chars = sum(len(c.text) for c in chapters)
        if engine == "gemini":
            return {"chars_total": chars, "google_cost_eur": 0.9, "user_price_eur": 99.0,
                    "list_price_eur": 99.0, "audio_seconds_est": 600, "model_label": "Gemini 3.8"}
        return {"chars_total": chars, "bytes_total": chars * 2, "cost_usd": 0.0,
                "user_price_eur": 50.0, "list_price_eur": 50.0,
                "model_label": "ABM TTS (studio) [PREMIUM+]"}

    monkeypatch.setattr(tts_engines, "estimate", fake_estimate)
    monkeypatch.setattr(routes_admin_jobs.pricing_common, "usd_eur_rate", lambda: 0.9)
    monkeypatch.setattr(routes_admin_jobs, "llm_cost_eur_per_char", lambda now=None: (1e-6, 12))
    jid = "est-job-1"
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[jid] = {"status": "analyzed",
                                   "info": _Info([_Ch(1, "a" * 1000), _Ch(2, "b" * 3000), _Ch(3, "c" * 500)])}
    try:
        c = audiobook_app.app.test_client()
        body = {"job_id": jid, "voices": ["gemini:flash38:Orus", "fish:s3pro:it-IT/Andrea",
                                          "fish:drama3:it-IT/Andrea"],
                "selected_chapters": [2, 3], "optimize": True, "lang": "it"}
        assert c.post("/admin/api/estimate", json=body).status_code == 401
        r = c.post("/admin/api/estimate", json=body, headers={"X-Admin-Token": "segreto"})
        assert r.status_code == 200
        d = r.get_json()
        assert d["text_chars"] == 3500 and d["chapters"] == 2
        gem, fish, drama = d["tts"]
        assert gem["cost_usd"] == 1.0 and gem["cost_eur"] == 0.9 and gem["audio_seconds"] == 600
        assert fish["cost_usd"] == 0.0 and fish["engine"] == "fish"
        assert fish["paid_cost_usd"] == 0.105                  # 7.000 byte a 15 $/M byte
        # il modello della voce distingue S3 Pro da Drama 3 (costo di GPU nella console)
        assert (gem["model_key"], fish["model_key"], drama["model_key"]) == ("flash38", "s3pro", "drama3")
        assert drama["model_label"] == "ABM TTS (drama)" and drama["chars"] == 3500
        assert "user_price_eur" not in str(d) and "list_price_eur" not in str(d)
        assert d["llm"] == {"chars": 3500, "basis_jobs": 12, "window_days": 60,
                            "cost_eur": 0.0035, "cost_usd": 0.0039}
        assert calls[0] == ("gemini", [2, 3], "it")
        r = c.post("/admin/api/estimate", json={"job_id": "nessuno"}, headers={"X-Admin-Token": "segreto"})
        assert r.status_code == 404
    finally:
        with audiobook_app._jobs_lock:
            audiobook_app.jobs.pop(jid, None)


def test_costo_llm_medio_dall_audit(monkeypatch):
    import routes_admin_jobs
    recs = [{"chars_total": 1_000_000, "google_cost_eur_actual": 0.30},
            {"chars_total": 3_000_000, "google_cost_eur_actual": 0.50},
            {"chars_total": 0, "google_cost_eur_actual": 9.0}]
    seen = {}

    def fake_iter(**kw):
        seen.update(kw)
        return iter(recs)

    monkeypatch.setattr(routes_admin_jobs.optimization_cost_audit, "iter_records", fake_iter)
    per_char, n = routes_admin_jobs.llm_cost_eur_per_char()
    assert n == 2 and abs(per_char - 0.2e-6) < 1e-12 and seen["outcome"] == "completed"
    monkeypatch.setattr(routes_admin_jobs.optimization_cost_audit, "iter_records", lambda **kw: iter([]))
    assert routes_admin_jobs.llm_cost_eur_per_char() == (None, 0)


def test_bozza_della_presentazione_solo_admin(monkeypatch):
    import catalog_description
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    seen = {}

    def fake_chat(system, user, **kw):
        seen.update(system=system, user=user, kw=kw)
        return "```\nAlice segue il Coniglio bianco.\n```"

    monkeypatch.setattr(catalog_description.llm_client, "chat_once", fake_chat)
    c = audiobook_app.app.test_client()
    body = {"meta": {"lang": "it", "title": "Alice", "author": "Lewis Carroll", "first_published": 1865,
                     "translator": "T. Pietrocola-Rossetti"},
            "excerpt": "Alice cominciava a sentirsi stanca. " * 500}
    assert c.post("/admin/api/draft_description", json=body).status_code == 401
    r = c.post("/admin/api/draft_description", json=body, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 200
    assert r.get_json() == {"text": "Alice segue il Coniglio bianco. L'audiolibro legge la traduzione di "
                                    "T. Pietrocola-Rossetti.", "words": 12}
    assert "Lingua della presentazione: italiano" in seen["user"] and "Prima pubblicazione: 1865" in seen["user"]
    assert len(seen["user"]) < catalog_description.MAX_EXCERPT_CHARS + 500
    assert "fornitori" in seen["system"]
    r = c.post("/admin/api/draft_description", json={"meta": {}}, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 400

    def no_llm(*a, **k):
        raise RuntimeError("LLM client not configured")

    monkeypatch.setattr(catalog_description.llm_client, "chat_once", no_llm)
    r = c.post("/admin/api/draft_description", json=body, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 503


def test_bozza_della_presentazione_con_i_capitoli(monkeypatch):
    """Una raccolta non si riduce al primo racconto: titoli di tutti i capitoli e
    inizio di quelli che l'apertura non mostra (Amok di Zweig, 19/12/2026)."""
    import catalog_description
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    seen = {}
    monkeypatch.setattr(catalog_description.llm_client, "chat_once",
                        lambda system, user, **kw: seen.update(system=system, user=user) or "Bozza.")
    opening = "Im März des Jahres 1912 ereignete sich im Hafen von Neapel ein merkwürdiger Unfall. " * 100
    body = {"meta": {"lang": "de", "title": "Amok"}, "excerpt": opening,
            "chapters": [{"title": "Der Amokläufer", "excerpt": opening[:1500]},
                         {"title": "Phantastische Nacht", "excerpt": "Die nachfolgenden\n Aufzeichnungen " * 90},
                         {"title": "Brief einer Unbekannten", "excerpt": "Als der bekannte Romanschriftsteller"},
                         "scarto"]}
    c = audiobook_app.app.test_client()
    r = c.post("/admin/api/draft_description", json=body, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 200
    user = seen["user"]
    assert "audiolibro" not in user + seen["system"]
    assert "Capitoli, in ordine di lettura (3):\n1. Der Amokläufer\n2. Phantastische Nacht\n3. Brief" in user
    assert "[1. Der Amokläufer]" not in user  # gia' nell'apertura
    assert "[2. Phantastische Nacht]\nDie nachfolgenden Aufzeichnungen" in user
    assert "[3. Brief einer Unbekannten]\nAls der bekannte Romanschriftsteller" in user
    # senza capitoli utilizzabili resta il solo inizio del testo
    r = c.post("/admin/api/draft_description", json={**body, "chapters": "I, II"},
               headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 200 and "Capitoli" not in seen["user"]


def test_bozza_con_molti_capitoli_resta_entro_il_tetto():
    import catalog_description as cd
    many = [{"title": f"Capitolo {i}", "excerpt": f"Apertura numero {i}. " + "parola " * 400} for i in range(1, 366)]
    block = cd._chapters_block(many, "")
    starts = [x for x in block.split("\n") if x.startswith("[")]
    assert len(starts) == cd.MAX_CHAPTER_STARTS
    assert starts[0].startswith("[1. ") and starts[-1].startswith("[365. ")
    assert "120. Capitolo 120" in block and "121. Capitolo 121\n122." not in block and "(altri 245)" in block
    assert len(block) < cd.CHAPTER_STARTS_TOTAL_CHARS + 120 * 30 + 24 * 40
    assert cd._chapters_block(many[:1], "") == "" and cd._chapters_block(None, "") == ""
    assert cd._cut("uno due tre", 7) == "uno due…" and cd._cut("uno due tre", 6) == "uno…"
    assert cd._cut("uno  due", 50) == "uno due"


def test_frase_sulla_traduzione_nella_lingua_del_libro(monkeypatch):
    import catalog_description as cd
    assert set(cd.TRANSLATION_CLOSING) == set(cd.AND_WORDS) == set(cd.LANG_NAMES)
    closing = cd.translation_closing
    assert closing({"lang": "fr", "translator": "Alzir Hella e Olivier Bournac"}) == \
        "Le livre audio lit la traduction française d'Alzir Hella et Olivier Bournac."
    assert closing({"lang": "fr", "translator": "Charles Baudelaire"}).endswith("française de Charles Baudelaire.")
    assert closing({"lang": "de-DE", "translator": "A. e B."}) == "Das Hörbuch liest die Übersetzung von A. und B."
    assert closing({"lang": "en", "translator": "Constance Garnett"}) == \
        "The audiobook reads the translation by Constance Garnett."
    for meta in ({"lang": "de"}, {"lang": "en", "translator": "anonymous"}, {"lang": "pl", "translator": "X"}):
        assert closing(meta) == ""
    monkeypatch.setattr(cd.llm_client, "chat_once", lambda *a, **k: "")
    assert cd.draft({"lang": "fr", "title": "Amok", "translator": "Alzir Hella"}, "") == ""


def test_bozza_della_scheda_solo_admin_e_ripulita(monkeypatch):
    import catalog_description
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    seen = {}

    def fake_chat(system, user, **kw):
        seen.update(system=system, user=user, kw=kw)
        return ('```json\n{"title": "Il turno", "author_name": "Luigi Pirandello", "author_sex": "m", '
                '"author_born": "1867", "author_died": 1936, "translator_name": null, "first_published": 1902, '
                '"edition": "Mondadori, Verona 1953", "form": "prosa", "archaic_language": false, '
                '"uncertain": ["first_published", "voce_inventata"], "notes": "Scritto nel 1895.", '
                '"prezzo": 3}\n```')

    monkeypatch.setattr(catalog_description.llm_client, "chat_once", fake_chat)
    c = audiobook_app.app.test_client()
    body = {"facts": {"lang": "it", "title": "Il turno", "author": "Luigi Pirandello", "author_died": 1936,
                      "source": "https://it.wikisource.org/wiki/Il_turno"},
            "excerpt": "TUTTI I ROMANZI DI LUIGI PIRANDELLO. IL TURNO. MONDADORI 1953. " * 200}
    assert c.post("/admin/api/draft_record", json=body).status_code == 401
    r = c.post("/admin/api/draft_record", json=body, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 200
    rec = r.get_json()["record"]
    assert rec["author_born"] == 1867 and rec["author_died"] == 1936 and rec["first_published"] == 1902
    assert rec["translator_name"] == "" and rec["translator_born"] is None
    assert rec["uncertain"] == ["first_published"] and "prezzo" not in rec and rec["form"] == "prosa"
    assert seen["kw"]["json_mode"] is True and "author_died: 1936" in seen["user"]
    assert len(seen["user"]) < catalog_description.RECORD_EXCERPT_CHARS + 500
    assert c.post("/admin/api/draft_record", json={"facts": {}},
                  headers={"X-Admin-Token": "segreto"}).status_code == 400

    monkeypatch.setattr(catalog_description.llm_client, "chat_once", lambda *a, **k: "non so")
    r = c.post("/admin/api/draft_record", json=body, headers={"X-Admin-Token": "segreto"})
    assert r.status_code == 502 and r.get_json()["error"] == "llm error: BadAnswer"


def test_scheda_ai_scarta_tipi_sbagliati():
    import catalog_description
    rec = catalog_description.clean_record({"author_born": True, "author_died": "1936?", "first_published": 99999,
                                            "author_sex": "x", "form": "romanzo", "archaic_language": "sì",
                                            "uncertain": "tutto", "title": ["x"], "notes": "n" * 900})
    assert rec["author_born"] is None and rec["author_died"] is None and rec["first_published"] is None
    assert rec["author_sex"] is None and rec["form"] == "" and rec["archaic_language"] is False
    assert rec["uncertain"] == [] and rec["title"] == "" and len(rec["notes"]) == 400
