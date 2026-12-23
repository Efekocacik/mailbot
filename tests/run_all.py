"""Runs every offline test suite and writes data/test_report.json for the progress report.

Run: .venv/bin/python3 tests/run_all.py
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
OUT_FILE = os.path.join(ROOT, "data", "test_report.json")
SUITES = ("test_channels.py", "test_ebay_flow.py", "test_fixes.py", "test_tones.py", "test_lexicon.py", "test_metrics.py",
          "test_rag.py", "test_rag_app.py", "test_rag_fixes.py", "test_ready.py")
TIMEOUT = 600


def run_suite(name):
    start = time.perf_counter()
    try:
        done = subprocess.run([sys.executable, os.path.join(HERE, name)], cwd=ROOT, capture_output=True, text=True,
                              timeout=TIMEOUT)
        output, code = done.stdout + done.stderr, done.returncode
    except subprocess.TimeoutExpired:
        output, code = f"Zaman aşımı: {TIMEOUT} saniye", -1
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    groups = [line for line in lines if line.startswith("OK ")]
    passed = code == 0 and any(line.startswith("ALL ") and line.endswith("PASSED") for line in lines)
    return {"name": name, "passed": passed, "groups": len(groups), "exit_code": code,
            "seconds": round(time.perf_counter() - start, 2),
            # a failing suite keeps its traceback, a passing one only its OK lines
            "lines": lines if not passed else [line for line in lines if line.startswith(("OK ", "ALL "))]}


def main():
    with ThreadPoolExecutor(4) as pool:  # each suite has its own process and temporary folder
        suites = list(pool.map(run_suite, SUITES))
    report = {"generated_at": datetime.now().isoformat(timespec="seconds"), "suites": suites,
              "total_groups": sum(s["groups"] for s in suites), "all_passed": all(s["passed"] for s in suites)}
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n{'paket':<22}{'sonuç':<10}{'test grubu':>11}{'süre':>9}")
    print("-" * 52)
    for s in suites:
        print(f"{s['name']:<22}{'GEÇTİ' if s['passed'] else 'KALDI':<10}{s['groups']:>11}{s['seconds']:>8.1f}s")
    print("-" * 52)
    print(f"{'Toplam':<32}{report['total_groups']:>11}   {'HEPSİ GEÇTİ' if report['all_passed'] else 'HATA VAR'}")
    for s in suites:
        if not s["passed"]:
            print(f"\n{s['name']} çıktısının sonu:")
            print("\n".join(s["lines"][-15:]))
    print(f"\nRapor yazıldı: {os.path.relpath(OUT_FILE, ROOT)}")
    sys.exit(0 if report["all_passed"] else 1)


if __name__ == "__main__":
    main()
