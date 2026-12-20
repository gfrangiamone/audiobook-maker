"""Il catalogo non paga mai S3 Pro: prova di gratuita' dal resoconto di Fish
(`fish_billing`), blocco dei modelli a pagamento (`ABM_FISH_FREE_ONLY`) e libro
fermo al primo chunk non letto (`ABM_FISH_NO_GAPS`)."""
import base64

import pytest

import fish_billing as fb
import fish_tts
import premium_chunk
from gemini_transport import TransportError

VOICE = "fish:s3pro:it-IT/Alessia"


class World:
    """Account finto: orologio, resoconto in ritardo di `lag` secondi."""

    def __init__(self, lag=30, free=True):
        self.t, self.lag, self.free, self.calls = 1000.0, lag, free, []
        self.reads = 0
        self.others_paid = 0
        self.error = None

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def call(self, n=5):
        self.calls.append((self.t, n, self.free))

    def read(self):
        self.reads += 1
        if self.error:
            raise self.error
        seen = [(n, free) for t, n, free in self.calls if t + self.lag <= self.t]
        return (float(sum(n for n, f in seen if f)),
                float(sum(n for n, f in seen if not f) + self.others_paid))

    def proof(self):
        return fb.FreeProof(self.read, self.call, clock=self.clock, sleep=self.sleep)


def test_proof_before_the_first_read_and_every_minute_after():
    w = World()
    p = w.proof()
    p.ensure()
    assert [n for _, n, _ in w.calls] == [5] and w.t == 1030          # una prova, attesa del resoconto
    reads = w.reads
    p.ensure()
    assert w.reads == reads                                           # la prova vale un minuto
    for _ in range(30):
        w.call(3000)
        w.t += 40
        p.ensure()
    assert [n for _, n, _ in w.calls].count(5) == 1                   # i byte gratuiti crescono: basta quello
    w.t += fb.STALE_S + 1
    p.ensure()
    assert [n for _, n, _ in w.calls].count(5) == 2                   # dopo una pausa lunga si riprova


def test_withdrawn_model_is_never_read():
    """`s3-pro-free` ritirato: Fish serve la prova con `s3-pro` e la fattura."""
    w = World(free=False)
    p = w.proof()
    with pytest.raises(fb.NotFree):
        p.ensure()
    assert len(w.calls) == 1                                          # 5 byte, 0,0001 $
    w.free = True
    with pytest.raises(fb.NotFree):
        p.ensure()                                                    # chiuso per un'ora
    assert len(w.calls) == 1
    w.t += fb.CLOSED_FOR_S
    p.ensure()                                                        # poi un'altra prova, che passa
    assert [n for _, n, _ in w.calls] == [5, 5] and not p.closed


def test_withdrawn_while_reading_stops_within_two_minutes():
    w = World()
    p = w.proof()
    p.ensure()
    for _ in range(10):
        w.call(3000)
        w.t += 20
        p.ensure()
    w.free, start = False, w.t
    with pytest.raises(fb.NotFree):
        for _ in range(100):
            w.call(3000)
            w.t += 20
            p.ensure()
    billed = [n for t, n, f in w.calls if not f]
    assert sum(1 for n in billed if n == 3000) <= 8 and w.t - start <= 160 + fb.PROOF_WAIT_S


def test_paid_use_of_someone_else_on_the_account_does_not_stop_the_catalogue():
    """Produzione e catalogo stanno sullo stesso account: il costo di `s3-pro`
    della produzione non e' del catalogo."""
    w = World()
    p = w.proof()
    p.ensure()
    for _ in range(20):
        w.others_paid += 5000
        w.t += 65
        p.ensure()
    assert not p.closed


def test_report_unavailable_is_tolerated_for_a_while():
    w = World()
    p = w.proof()
    p.ensure()
    w.error = fb.UsageError("HTTP 503")
    w.t += 61
    p.ensure()
    w.t += fb.GRACE_S
    with pytest.raises(fb.UsageError):
        p.ensure()
    w.error = None
    w.call(3000)
    w.t += 31
    p.ensure()
    assert not p.closed


def test_usage_report_split_by_model_and_cost(monkeypatch):
    doc = {"days": [{"items": [
        {"model": "s3-pro-free", "quantity": "100", "cost_usd": "0"},
        {"model": "s2.1-pro-free", "quantity": "7", "cost_usd": "0"},
        {"model": "s3-pro", "quantity": "40", "cost_usd": "0.0006"}]}, {"items": []}]}
    seen = []
    monkeypatch.setattr(fb, "_get", lambda path, key, **kw: seen.append((path, kw)) or doc)
    assert fb.usage_bytes("k", "2026-12-20", "s3-pro-free") == (100.0, 40.0)
    assert seen == [("/v1/billing/usage", {"from": "2026-12-20", "product": "tts"})]


def test_two_keys_of_one_account_share_the_proof(monkeypatch):
    opened = []

    class Stub:
        def __init__(self, read, probe):
            opened.append(read())

        def ensure(self):
            return None

    def read(key, since, model):
        if key == "senza-scope":
            raise fb.NotReadable("HTTP 403")
        return key

    monkeypatch.setattr(fb, "FreeProof", Stub)
    book = fb.ProofBook("s3-pro-free", None, read=read, team=lambda k: "altro" if k == "altrove" else "T")
    keys = ["senza-scope", "con-scope", "altrove"]
    for key in keys + keys:
        book.ensure(key, keys)
    assert opened == ["con-scope", "altrove"]                         # una prova per account
    with pytest.raises(fb.NotReadable):
        fb.ProofBook("s3-pro-free", None, read=read, team=lambda k: "T").ensure("senza-scope", ["senza-scope"])


# --- nel motore --------------------------------------------------------------------------

class Resp:
    def __init__(self, status=200, content=b"\x00\x00" * 44100, body=None):
        self.status_code, self.content, self._body = status, content, body or {}
        self.headers, self.text = {}, str(body or "")

    def json(self):
        return self._body


@pytest.fixture
def free_only(monkeypatch):
    """Istanza del catalogo con un account che ha credito. `w` e' l'account."""
    w = World()
    for k, v in {"ABM_FISH_FREE_ONLY": "1", "ABM_FISH_API_KEY": "chiave-1", "ABM_FISH_BACKEND": "fish",
                 "ABM_FISH_DIRECT_MODEL": "s3-pro-free,s3-pro", "ABM_FISH_FREE_UNTIL": "2030-12-31"}.items():
        monkeypatch.setenv(k, v)
    fish_tts._reset_for_test()
    posts = []

    def post(url, data=None, headers=None, timeout=None):
        posts.append(headers["model"])
        w.call()
        return Resp()

    monkeypatch.setattr(fish_tts.requests, "post", post)
    monkeypatch.setattr(fb, "usage_bytes", lambda key, since, model: w.read())
    monkeypatch.setattr(fb, "team_of", lambda key: "T")
    real = fb.ProofBook
    monkeypatch.setattr(fb, "ProofBook", lambda model, probe: real(
        model, probe, read=lambda k, s, m: fb.usage_bytes(k, s, m), team=lambda k: "T"))
    monkeypatch.setattr(fb.time, "sleep", w.sleep)
    real_init = fb.FreeProof.__init__
    monkeypatch.setattr(fb.FreeProof, "__init__",
                        lambda self, r, p: real_init(self, r, p, clock=w.clock, sleep=w.sleep))
    w.posts = posts
    yield w
    fish_tts._reset_for_test()


REF = {"data": base64.b64encode(b"x").decode(), "format": "flac", "transcript": "t"}


def test_paid_names_are_ignored_whatever_the_environment_says(free_only, monkeypatch):
    monkeypatch.setenv("ABM_FISH_OR_MODEL", "fish-audio/s3-pro")
    assert fish_tts.direct_models() == ["s3-pro-free"]
    assert fish_tts.or_model() == "fish-audio/s3-pro:free"
    assert fish_tts.is_free_channel() and fish_tts.cost_usd_per_mchar() == 0.0
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", "s3-pro")
    assert fish_tts.direct_models() == [] and not fish_tts._channel_configured("fish")
    # ultimo sbarramento, se un nome a pagamento arrivasse fin qui
    with pytest.raises(TransportError) as e:
        fish_tts._call_direct("Ciao.", REF, 1.0, 90, "s3-pro")
    assert e.value.kind == "fatal" and "s3-pro" not in free_only.posts
    monkeypatch.delenv("ABM_FISH_FREE_ONLY")                          # la produzione non cambia
    assert fish_tts.direct_models() == ["s3-pro"] and fish_tts.or_model() == "fish-audio/s3-pro"


def test_book_chunk_goes_out_only_after_the_proof(free_only):
    fish_tts._call_direct("Ciao.", REF, 1.0, 90, "s3-pro-free")
    assert free_only.posts == ["s3-pro-free"] * 2                     # prova e chunk


def test_withdrawn_free_model_blocks_the_chunk(free_only):
    free_only.free = False
    for _ in range(3):
        with pytest.raises(TransportError) as e:
            fish_tts._call_direct("Ciao.", REF, 1.0, 90, "s3-pro-free")
        assert e.value.kind == "fatal" and "chiave" not in str(e.value)
    assert free_only.posts == ["s3-pro-free"]                         # solo la prova


@pytest.mark.parametrize("day,ok", [("2026-12-31", True), ("2027-01-01", False)])
def test_unreadable_account_stops_at_the_announced_end(free_only, monkeypatch, day, ok):
    """Chiave senza `billing:read`: la data del 2030 non basta a fidarsi."""
    def unreadable(*a):
        raise fb.NotReadable("HTTP 403")

    monkeypatch.setattr(fb, "usage_bytes", unreadable)
    monkeypatch.setattr(fish_tts, "_today", lambda now=None: fish_tts.datetime.date.fromisoformat(day))
    if ok:
        fish_tts._call_direct("Ciao.", REF, 1.0, 90, "s3-pro-free")
        assert free_only.posts == ["s3-pro-free"]
    else:
        with pytest.raises(TransportError) as e:
            fish_tts._call_direct("Ciao.", REF, 1.0, 90, "s3-pro-free")
        assert e.value.kind == "fatal" and not free_only.posts


@pytest.mark.parametrize("exc", [RuntimeError("5 tentativi"), fish_tts.FishFatalError("rifiutato")])
def test_unread_chunk_stops_the_book_only_where_asked(monkeypatch, tmp_path, exc):
    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(fish_tts, "synthesize", boom)
    out = tmp_path / "c.pcm"
    assert premium_chunk.generate_chunk_pcm_fish("Una frase.", VOICE, str(out)) is False and out.exists()
    out.unlink()
    monkeypatch.setenv("ABM_FISH_NO_GAPS", "1")
    with pytest.raises(fish_tts.FishUnavailable):
        premium_chunk.generate_chunk_pcm_fish("Una frase.", VOICE, str(out))
    assert not out.exists()


def test_console_refusal_is_final():
    """410 dall'inoltro: la console non accendera' un pod, niente attesa."""
    e = fish_tts._selfhosted_error(Resp(410, b"", {"message": "x"}))
    assert e.kind == "fatal" and "Drama 3 non disponibile" in str(e)
    assert fish_tts._selfhosted_error(Resp(503)).kind == "rate_limited"
