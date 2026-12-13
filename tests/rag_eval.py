"""Retrieval quality on the committed demo knowledge base: hit@1, hit@3 and MRR for BM25, vector and hybrid.

Uses the real local bge-m3 through Ollama when it is reachable (vector and hybrid are skipped otherwise). Not part of
run_all: it needs the model. The index is built in a temporary folder, so data/rag/ is not touched.

Run: .venv/bin/python3 tests/rag_eval.py      -> prints a table and writes data/rag_eval.json
"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import llm  # noqa: E402
import rag  # noqa: E402
import storage  # noqa: E402

OUT_FILE = os.path.join(storage.DATA_DIR, "rag_eval.json")
P = "knowledge/urunler.csv"

# (question, channel, group, [(expected source, sku or "")]) - any listed source counts as right.
LABELLED = [
    # Turkish question, Turkish document
    ("Bu kupalar bulaşık makinesine girer mi?", "trendyol", "tr-tr", [(P, "KUPA-SET-4")]),
    ("Cam saklama kabı fırına girer mi?", "trendyol", "tr-tr", [(P, "CAM-KAP-10")]),
    ("Bluetooth kulaklığın garantisi kaç yıl?", "hepsiburada", "tr-tr", [(P, "BT-200")]),
    ("Kulaklığın şarjı kaç saat gidiyor?", "hepsiburada", "tr-tr", [(P, "BT-200")]),
    ("Beyaz rengi ne zaman gelir?", "hepsiburada", "tr-tr", [(P, "BT-200"), ("knowledge/sss.md", "")]),
    ("Ürünü iade etmek istiyorum, kaç gün içinde gönderebilirim?", "trendyol", "tr-tr",
     [("knowledge/iade_politikasi.md", "")]),
    ("Ürün kırık geldi, ne yapmalıyım?", "trendyol", "tr-tr", [("knowledge/iade_politikasi.md", "")]),
    ("Siparişim hangi kargo firmasıyla gelir?", "hepsiburada", "tr-tr", [("knowledge/kargo.md", "")]),
    ("Kargo kaç günde teslim edilir?", "amazon", "tr-tr", [("knowledge/kargo.md", "")]),
    ("Şirket adına fatura kesebilir misiniz?", "trendyol", "tr-tr", [("knowledge/sss.md", "")]),
    ("Kablonun 2 metre seçeneği var mı?", "amazon", "tr-tr", [(P, "USBC-60W")]),
    ("Telefon kılıfı Samsung S24'e uyar mı?", "amazon", "tr-tr", [(P, "KLF-SLK")]),
    ("Mazeret sınavına nasıl başvurabilirim?", "cankaya", "tr-tr", [("knowledge/ders_yonetmeligi.md", "")]),
    ("Devamsızlık sınırı yüzde kaç?", "cankaya", "tr-tr", [("knowledge/ders_yonetmeligi.md", "")]),
    ("Para iadesi kartıma ne zaman yansır?", "amazon", "tr-tr", [("knowledge/iade_politikasi.md", "")]),
    # English question, English document
    ("Is this mug dishwasher safe?", "ebay", "en-en", [(P, "MUG-HC-01")]),
    ("How long does Royal Mail delivery take?", "ebay", "en-en", [("knowledge/shipping.md", "")]),
    ("Do you offer gift wrapping?", "ebay", "en-en", [("knowledge/faq.md", "")]),
    ("Can I return the mug if I changed my mind?", "ebay", "en-en", [("knowledge/returns_policy.md", "")]),
    ("The mug arrived cracked, what should I do?", "ebay", "en-en", [("knowledge/returns_policy.md", "")]),
    ("Can I put the espresso cup in the microwave?", "ebay", "en-en", [(P, "ESP-HC-01")]),
    # Turkish question, English document (an eBay buyer writing Turkish)
    ("Kupa bulaşık makinesinde yıkanabilir mi?", "ebay", "tr-en", [(P, "MUG-HC-01")]),
    ("Yurt dışına gönderim kaç gün sürer?", "ebay", "tr-en", [("knowledge/shipping.md", "")]),
    ("Hediye paketi yapıyor musunuz?", "ebay", "tr-en", [("knowledge/faq.md", "")]),
    ("Kupaya isim yazdırabilir miyim?", "ebay", "tr-en", [("knowledge/faq.md", "")]),
    ("Kırık gelen kupayı iade edebilir miyim?", "ebay", "tr-en", [("knowledge/returns_policy.md", "")]),
    # English question, Turkish document
    ("How many years of warranty do the headphones have?", "hepsiburada", "en-tr", [(P, "BT-200")]),
    ("Which courier do you use for Trendyol orders?", "trendyol", "en-tr", [("knowledge/kargo.md", "")]),
    ("Can the glass containers go in the oven?", "trendyol", "en-tr", [(P, "CAM-KAP-10")]),
    ("How do I apply for a make-up exam?", "cankaya", "en-tr", [("knowledge/ders_yonetmeligi.md", "")]),
    ("Can I get an invoice for my company?", "amazon", "en-tr", [("knowledge/sss.md", "")]),
    ("How many days do I have to return an item?", "trendyol", "en-tr", [("knowledge/iade_politikasi.md", "")]),
]

# Unrelated questions: the right answer is no source at all.
NEGATIVES = [
    ("Bugün hava nasıl olacak?", "trendyol"),
    ("What is the capital of France?", "ebay"),
    ("Futbol maçı kaçta başlıyor?", "hepsiburada"),
    ("Can you recommend a good restaurant in London?", "ebay"),
    ("Bilgisayarım açılmıyor, ne yapmalıyım?", "amazon"),
    ("Bilgisayarım açılmıyor", "trendyol"),  # 'bilgisayar' shares a prefix with 'bilgi…' in the documents
    ("Hocam yarın derste quiz var mı?", "cankaya"),
]

MODES = ("bm25", "vector", "hybrid")


def is_right(hit, expected):
    return any(hit["source"] == source and (not sku or hit.get("sku") == sku) for source, sku in expected)


def evaluate(kb, mode):
    ranks, rows, ms = [], [], []
    for question, channel, group, expected in LABELLED:
        start = time.perf_counter()
        result = kb.search(question, channel=channel, top_k=3, mode=mode)
        ms.append((time.perf_counter() - start) * 1000)
        rank = next((i + 1 for i, h in enumerate(result["hits"]) if is_right(h, expected)), None)
        ranks.append((group, rank))
        rows.append({"question": question, "channel": channel, "group": group, "rank": rank,
                     "top": [f"{h['source']}{'#' + h['sku'] if h.get('sku') else ''}" for h in result["hits"]]})
    empty = 0
    for question, channel in NEGATIVES:
        result = kb.search(question, channel=channel, top_k=3, mode=mode)
        empty += not result["hits"]

    def summary(items):
        n = len(items) or 1
        return {"n": len(items), "hit@1": round(sum(r == 1 for _, r in items) / n, 3),
                "hit@3": round(sum(r is not None and r <= 3 for _, r in items) / n, 3),
                "mrr": round(sum(1 / r for _, r in items if r) / n, 3)}

    groups = {g: summary([x for x in ranks if x[0] == g]) for g in ("tr-tr", "en-en", "tr-en", "en-tr")}
    return {**summary(ranks), "by_group": groups, "negatives_empty": f"{empty}/{len(NEGATIVES)}",
            "avg_ms": round(sum(ms) / len(ms), 1), "questions": rows}


def reachable_model(settings):
    try:
        installed = llm.ollama_models(settings)
    except RuntimeError as e:
        return False, str(e)
    model = settings.get("rag_embed_model") or rag.DEFAULT_EMBED_MODEL
    if not llm.is_installed(model, installed):
        return False, f"{model} yüklü değil"
    return True, model


def main():
    settings = {"ollama_url": os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"),
                "rag_embed_model": rag.DEFAULT_EMBED_MODEL}
    ok, detail = reachable_model(settings)
    index_dir = tempfile.mkdtemp(prefix="rag-eval-")
    try:
        kb = rag.KnowledgeBase(dirs=[(rag.KNOWLEDGE_DIR, "knowledge")], index_dir=index_dir, settings=settings)
        start = time.perf_counter()
        status = kb.refresh(force=True)
        index_seconds = round(time.perf_counter() - start, 2)
        results, raw = {}, {}
        for mode in MODES:
            if mode != "bm25" and status["mode"] != "hybrid":
                results[mode] = {"skipped": status["note"] or detail}
                continue
            results[mode] = evaluate(kb, mode)
            saved = rag.BM25_MIN_COVERAGE, rag.VECTOR_MIN, rag.HYBRID_BM25_MIN_COS
            # ranking quality alone, no relevance cutoff
            rag.BM25_MIN_COVERAGE, rag.VECTOR_MIN, rag.HYBRID_BM25_MIN_COS = 0.0, -1.0, -1.0
            try:
                plain = evaluate(kb, mode)
            finally:
                rag.BM25_MIN_COVERAGE, rag.VECTOR_MIN, rag.HYBRID_BM25_MIN_COS = saved
            raw[mode] = {k: plain[k] for k in ("n", "hit@1", "hit@3", "mrr", "negatives_empty")}
    finally:
        shutil.rmtree(index_dir, ignore_errors=True)
    report = {"generated_at": datetime.now().isoformat(timespec="seconds"), "embed_model": status["embed_model"],
              "embeddings": "ok" if ok else detail, "index": {k: status[k] for k in ("mode", "docs", "chunks")},
              "index_seconds": index_seconds, "labelled": len(LABELLED), "negatives": len(NEGATIVES),
              "thresholds": {"bm25_min_coverage": rag.BM25_MIN_COVERAGE, "vector_min": rag.VECTOR_MIN,
                             "hybrid_bm25_min_cos": rag.HYBRID_BM25_MIN_COS,
                             "hybrid_bm25_min_words": rag.HYBRID_BM25_MIN_WORDS,
                             "rrf_k": rag.RRF_K, "top_k": 3},
              "modes": results, "without_cutoff": raw}
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"Gömme modeli: {status['embed_model']} ({report['embeddings']}), {status['docs']} dosya, "
          f"{status['chunks']} parça, indeks {index_seconds} s")
    print(f"\n{'mod':<8}{'hit@1':>7}{'hit@3':>7}{'MRR':>7}  {'tr-tr':>6}{'en-en':>6}{'tr-en':>6}{'en-tr':>6}"
          f"  {'ilgisiz boş':>11}{'ms':>7}")
    for mode in MODES:
        r = results[mode]
        if "skipped" in r:
            print(f"{mode:<8}atlandı: {r['skipped']}")
            continue
        g = r["by_group"]
        print(f"{mode:<8}{r['hit@1']:>7.3f}{r['hit@3']:>7.3f}{r['mrr']:>7.3f}  "
              f"{g['tr-tr']['hit@3']:>6.2f}{g['en-en']['hit@3']:>6.2f}{g['tr-en']['hit@3']:>6.2f}{g['en-tr']['hit@3']:>6.2f}"
              f"  {r['negatives_empty']:>11}{r['avg_ms']:>7.1f}")
    if raw:
        print("\neşik olmadan (yalnızca sıralama):")
        for mode, r in raw.items():
            print(f"{mode:<8}{r['hit@1']:>7.3f}{r['hit@3']:>7.3f}{r['mrr']:>7.3f}  ilgisiz boş {r['negatives_empty']}")
    print(f"\nRapor yazıldı: {os.path.relpath(OUT_FILE, os.path.join(os.path.dirname(__file__), '..'))}")


if __name__ == "__main__":
    main()
