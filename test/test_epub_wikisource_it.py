"""EPUB di Wikisource in italiano (ws-export): la capolettera ({{Capolettera}})
e' un blocco <div class="dropinitial"> prima del paragrafo. Il turno di
Pirandello (catalogo, 18/12/2026) cominciava con "- G" letto da solo e poi
"iovane d'oro"."""
import epub_to_tts as E


def _text(body):
    return " ".join(E.html_to_text(f"<html><body>{body}</body></html>").split())


def _paragraphs(body):
    text = E.html_to_text(f"<html><body>{body}</body></html>")
    return [" ".join(p.split()) for p in text.split("\n") if p.strip()]


def test_capolettera_in_blocco_si_unisce_al_maiuscoletto_del_paragrafo():
    body = ('<span class="mw-empty-elt"></span>'
            '<div class="dropinitial" style="font-size: 3em; margin: 0em .1em 0em 0em;">- G</div>'
            '<p><span style="font-variant:small-caps">iovane</span> d’oro, sí sí, giovane d’oro!</p>'
            '<span>\n\n</span><p>– Ragioniamo!</p>')
    assert _paragraphs(body) == ["- Giovane d’oro, sí sí, giovane d’oro!", "– Ragioniamo!"]


def test_capolettera_in_blocco_senza_maiuscoletto():
    assert _text('<div class="dropinitial">C</div><p>ome tutte le sere.</p>') == "Come tutte le sere."


def test_capolettera_in_blocco_seguita_da_un_altra_parola_resta_staccata():
    assert _text('<div class="dropinitial">E</div><p> poi venne la sera.</p>') == "E poi venne la sera."


def test_capolettera_in_blocco_in_immagine_si_legge_dall_alt():
    body = ('<div class="dropinitial"><span typeof="mw:File"><img src="q.png" alt="Q"/></span></div>'
            '<p><span style="font-variant: small-caps">uel</span> ramo del lago.</p>')
    assert _text(body) == "Quel ramo del lago."


def test_capolettera_in_immagine_con_a_capo_in_testa_al_paragrafo():
    # I promessi sposi (1840), capitolo IV: paragrafo vuoto e a capo per la
    # capolettera flottante, letti "I" e poi "l sole non era ancor..."
    body = ('<p>CAPITOLO IV.</p>'
            '<div class="dropinitial"><span typeof="mw:File"><a href="x" title="I">'
            '<img src="i.jpg" alt="I"/></a></span></div>'
            '<p><br/></p><span>\n</span><p><br/>\n<br/>\nl sole non era ancor tutto apparso.</p>')
    assert _paragraphs(body) == ["CAPITOLO IV.", "Il sole non era ancor tutto apparso."]


def _image_initial(letter, rest):
    return (f'<div class="dropinitial"><span typeof="mw:File"><img src="x.jpg" alt="{letter}"/></span></div>'
            f'<p><br/></p><p>{rest}</p>')


def test_capolettera_che_e_gia_una_parola_resta_staccata_dall_articolo():
    # I promessi sposi (1840), capitolo XXVI: "A" + "una siffatta domanda"
    assert _text(_image_initial("A", "una siffatta domanda.")) == "A una siffatta domanda."
    assert _text(_image_initial("E", "il giorno dopo.")) == "E il giorno dopo."


def test_vocale_iniziale_che_non_precede_un_articolo_si_unisce():
    assert _text(_image_initial("E", "gli disse.")) == "Egli disse."
    assert _text(_image_initial("O", "gni cosa.")) == "Ogni cosa."
    assert _text(_image_initial("A", "nche noi.")) == "Anche noi."


def test_capolettera_in_blocco_prima_di_un_titolo_non_entra_nel_titolo():
    paras = _paragraphs('<div class="dropinitial">A</div><h3>Capitolo primo</h3><p>Testo.</p>')
    assert "Capitolo primo" in paras and "Testo." in paras
