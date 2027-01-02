"""book_parse_worker — legge un libro in un processo a parte (vedi `book_guard`).

Lanciato come script: `python book_parse_worker.py <tipo> <file> <uscita> <MB>`.
Scrive nell'uscita il libro o l'errore del parser; prima ancora, in
`<uscita>.meta`, quanto e' grande il file (pagine, voci dell'archivio): se la
lettura non arriva in fondo e' quello che resta per capire. Esce con
`EXIT_MEMORY` quando la memoria finisce.

`parse(kind, path)` e' anche il dispatch unico dei quattro parser, usato da
`audiobook_app` quando l'isolamento e' spento.
"""
import json
import os
import sys
import zipfile

KINDS = ("epub", "pdf", "txt", "abm")
EXIT_MEMORY = 3
# Spazio di indirizzi oltre il tetto di RAM: librerie, interprete, arene. Il
# tetto vero lo sorveglia il padre; questo ferma i salti piu' rapidi del suo giro.
_ADDRESS_SPACE_SLACK_MB = 1024


def _load_parsers(kind):
    if kind == "pdf":
        from pdf_to_tts import parse_pdf
        return {"pdf": parse_pdf}
    if kind == "epub":
        from epub_to_tts import parse_epub
        return {"epub": parse_epub}
    import plain_parsers
    return {"txt": plain_parsers.parse_txt, "abm": plain_parsers.parse_abm}


def parse(kind, path, parsers=None):
    """(BookInfo, copertina) del libro; la copertina c'e' solo per gli .abm."""
    parser = (parsers or _load_parsers(kind))[kind]
    if parser is None:
        raise RuntimeError("PDF parser non disponibile (PyMuPDF mancante)")
    return parser(path) if kind == "abm" else (parser(path), None)


def _measure(kind, path):
    if kind == "pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            return {"pages": doc.page_count}
    if kind in ("epub", "abm"):
        with zipfile.ZipFile(path) as zf:
            entries = zf.infolist()
        return {"entries": len(entries), "unpacked_mb": round(sum(e.file_size for e in entries) / 2**20, 1)}
    return {}


def _limit_self(max_mb):
    """Solo Linux. Se la macchina resta comunque senza memoria, il kernel
    sceglie questo processo e non il servizio."""
    try:
        import resource
        limit = (max_mb + _ADDRESS_SPACE_SLACK_MB) * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        with open("/proc/self/oom_score_adj", "w", encoding="ascii") as fh:
            fh.write("1000")
        os.nice(5)
    except (ImportError, OSError, ValueError) as e:
        print(f"[book-guard] limiti del processo non applicati: {e}", flush=True)


def _dump(path, data):
    # surrogatepass: un libro rovinato puo' contenere surrogati spaiati.
    with open(path, "w", encoding="utf-8", errors="surrogatepass") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _is_memory_error(e):
    return isinstance(e, MemoryError) or "malloc" in str(e).lower()      # MuPDF


def main(argv):
    kind, path, out, max_mb = argv[0], argv[1], argv[2], int(argv[3])
    _limit_self(max_mb)
    try:
        try:
            _dump(out + ".meta", _measure(kind, path))
        except Exception as e:      # noqa: BLE001  (il parser dira' cosa non va)
            if _is_memory_error(e):
                raise
        info, cover = parse(kind, path)
        book = dict(vars(info), chapters=[vars(c) for c in info.chapters])
        if cover:
            with open(out + ".cover", "wb") as fh:
                fh.write(cover["data"])
        _dump(out, {"book": book, "cover": cover["filename"] if cover else None})
    except Exception as e:      # noqa: BLE001
        if _is_memory_error(e):
            return EXIT_MEMORY
        _dump(out, {"error": f"{type(e).__name__}: {e}"})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
