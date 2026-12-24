"""Legature tipografiche sciolte senza spezzare la parola.

Ticket 23/12/2026 ("Iron Rider"): "ﬁve" usciva "fi ve" oltre 600 volte. Lo
spazio lo mette PyMuPDF quando scioglie lui la legatura, e solo con certi font:
qui lo si imita, perche' i font di serie non lo riproducono.
"""
import re

import fitz

import pdf_to_tts as P

LINE = "At ﬁve he ﬁnally stepped oﬀ the ﬂoor of the eﬃcient baﬄed stafi."


def test_le_legature_restano_dentro_la_parola(tmp_path):
    doc = fitz.open()
    page = doc.new_page()
    writer = fitz.TextWriter(page.rect)
    writer.append((72, 100), LINE, font=fitz.Font("tiro"), fontsize=12)
    writer.write_text(page)
    doc = fitz.open("pdf", doc.tobytes())
    text = P._extract_page_text_filtered(doc[0], 12, set())
    assert text == "At five he finally stepped off the floor of the efficient baffled stafi."


class _SplittingPage:
    """Pagina il cui font fa spezzare le parole se le legature non si tengono."""

    def get_text(self, kind, flags=0):
        text = LINE
        if not flags & fitz.TEXT_PRESERVE_LIGATURES:
            text = re.sub("[ﬀ-ﬆ]", lambda m: m.group().translate(P._LIGATURES) + " ", text)
        span = {"text": text, "size": 12, "flags": 0}
        return {"blocks": [{"type": 0, "bbox": (72, 90, 500, 104),
                            "lines": [{"bbox": (72, 90, 500, 104), "spans": [span]}]}]}


def test_la_parola_non_si_spezza_con_i_font_che_la_spezzavano():
    (block,) = P._page_dict_blocks(_SplittingPage())
    assert block["lines"][0]["spans"][0]["text"] == (
        "At five he finally stepped off the floor of the efficient baffled stafi.")


def test_titoli_dei_segnalibri_senza_legature():
    class Doc:
        def get_toc(self, simple=True):
            return [[1, "The ﬁrst ﬂame", 1]]
    assert P._get_pdf_outline(Doc()) == [(1, "The first flame", 0)]
