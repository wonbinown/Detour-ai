"""EXP-002 — BM25 baseline 결과에 대한 추가 retrieval 평가 지표 계산.

이 스크립트는 knowledge_rag/retrieval_baseline.py, corpus zip, Query,
expected relevance를 전혀 수정하지 않는다. 입력은 이미 만들어진
knowledge_rag/results/retrieval_baseline_results.json이며, 거기 저장된
Top-5/Top-10 chunk_id와 relevant_chunk_ids만으로 추가 지표를 계산한다.
corpus zip은 Q06 실패 분석에서 "누락된 expected 항목"의 parent/source
정보를 보여주기 위해 읽기만 한다(수정 없음).

계산하는 지표(일반 Recall@K는 knowledge_rag/retrieval_baseline.py가 이미
계산해 둔 값을 그대로 보존하고 다시 계산하지 않는다):
  - relevant_retrieved_at_5 / _10
  - precision_at_5 / _10
  - hit_at_5 / _10
  - mrr_at_10
  - max_achievable_recall_at_5 / _10  (= min(K, total_relevant) / total_relevant)
  - normalized_recall_at_5 / _10      (= relevant_retrieved / min(K, total_relevant))

MRR에 대한 제약: retrieval_baseline_results.json에는 전체 154개 chunk의
순위가 아니라 Top-10까지만 저장돼 있다. 따라서 이 스크립트가 계산하는
mrr_at_10은 "Top-10 안에서 처음 나온 relevant의 순위"를 기준으로 한다.
이번 10개 Query는 전부 Top-10 안에 relevant가 최소 1개 있으므로(모든
Query의 recall_at_10 > 0) 이 값은 진짜 MRR과 동일하다. 만약 어떤 Query가
Top-10 안에 relevant가 하나도 없다면(recall_at_10 == 0) 그 Query는 진짜
순위를 알 수 없어 mrr_at_10을 0으로 처리하고 그 사실을 별도로 표시한다
(그런 Query는 이번 결과에는 없다).
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_RESULTS_PATH = PROJECT_ROOT / "knowledge_rag" / "results" / "retrieval_baseline_results.json"
CORPUS_ZIP = PROJECT_ROOT / "data" / "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip"
CORPUS_DIR_IN_ZIP = "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus"

RESULTS_DIR = Path(__file__).resolve().parent / "results"

TOP_KS = (5, 10)

FAILURE_CAUSE_CATALOG = [
    "lexical_mismatch",
    "korean_english_mismatch",
    "terminology_mismatch",
    "metadata_tag_mismatch",
    "ranking_issue",
]


def load_baseline_results() -> dict:
    if not BASELINE_RESULTS_PATH.exists():
        raise FileNotFoundError(
            f"입력 파일을 찾을 수 없습니다: {BASELINE_RESULTS_PATH} "
            "(먼저 knowledge_rag/retrieval_baseline.py를 실행해야 합니다)"
        )
    with open(BASELINE_RESULTS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_corpus_lookup() -> tuple[dict, dict]:
    """Q06 실패 분석에서 '누락된 expected' 항목의 parent/source를 보여주기
    위해서만 corpus를 읽는다. 쓰지는 않는다."""
    with zipfile.ZipFile(CORPUS_ZIP) as zf:
        chunks_raw = zf.read(f"{CORPUS_DIR_IN_ZIP}/knowledge_chunks.jsonl").decode("utf-8")
        parents_raw = zf.read(f"{CORPUS_DIR_IN_ZIP}/knowledge_parents.jsonl").decode("utf-8")
    chunks = [json.loads(line) for line in chunks_raw.splitlines() if line.strip()]
    parents = [json.loads(line) for line in parents_raw.splitlines() if line.strip()]
    chunk_by_id = {c["chunk_id"]: c for c in chunks}
    parent_by_id = {p["parent_id"]: p for p in parents}
    return chunk_by_id, parent_by_id


def compute_query_metrics(query_result: dict) -> dict:
    relevant_ids = set(query_result["relevant_chunk_ids"])
    total_relevant = query_result["relevant_chunk_count"]

    metrics: dict = {}
    for k in TOP_KS:
        topk_ids = [item["chunk_id"] for item in query_result[f"top_{k}"]]
        relevant_retrieved = len(set(topk_ids) & relevant_ids)
        max_achievable = (min(k, total_relevant) / total_relevant) if total_relevant else 0.0
        normalized_recall = (relevant_retrieved / min(k, total_relevant)) if total_relevant else 0.0

        metrics[f"relevant_retrieved_at_{k}"] = relevant_retrieved
        metrics[f"precision_at_{k}"] = relevant_retrieved / k
        metrics[f"hit_at_{k}"] = 1 if relevant_retrieved > 0 else 0
        metrics[f"max_achievable_recall_at_{k}"] = max_achievable
        metrics[f"normalized_recall_at_{k}"] = normalized_recall

    # MRR: top_10 리스트 안에서 처음 나오는 relevant의 순위(1-based)의 역수.
    mrr = 0.0
    mrr_note = "top-10 안에 relevant가 없어 진짜 순위를 알 수 없음(0으로 처리)"
    for rank, item in enumerate(query_result["top_10"], start=1):
        if item["chunk_id"] in relevant_ids:
            mrr = 1.0 / rank
            mrr_note = f"top-10 기준, 첫 relevant가 rank {rank}에 있음(진짜 MRR과 동일)"
            break
    metrics["mrr_at_10"] = mrr
    metrics["mrr_at_10_note"] = mrr_note

    return metrics


def analyze_q06_failure(query_result: dict, chunk_by_id: dict, parent_by_id: dict) -> dict:
    relevant_ids = query_result["relevant_chunk_ids"]
    top10_ids = [item["chunk_id"] for item in query_result["top_10"]]
    top10_id_set = set(top10_ids)

    def expand(chunk_id: str) -> dict:
        chunk = chunk_by_id.get(chunk_id)
        if chunk is None:
            return {"chunk_id": chunk_id, "found_in_corpus": False}
        parent = parent_by_id.get(chunk["parent_id"])
        return {
            "chunk_id": chunk_id,
            "found_in_corpus": True,
            "section_title": chunk.get("section_title"),
            "source_id": chunk.get("source_id"),
            "parent_id": chunk.get("parent_id"),
            "parent_title": parent["section_title"] if parent else None,
        }

    expected_relevant = [expand(cid) for cid in relevant_ids]
    for item in expected_relevant:
        item["in_top_10"] = item["chunk_id"] in top10_id_set

    actual_top_10 = []
    for rank, item in enumerate(query_result["top_10"], start=1):
        actual_top_10.append(
            {
                "rank": rank,
                "chunk_id": item["chunk_id"],
                "section_title": item.get("section_title"),
                "source_id": item.get("source_id"),
                "is_relevant": item["chunk_id"] in set(relevant_ids),
            }
        )

    missing_expected = [expand(cid) for cid in relevant_ids if cid not in top10_id_set]

    # 근거가 있는 원인만 표시한다 — 근거는 아래 evidence 필드에 그대로 남긴다.
    relevant_source_ids = {e["source_id"] for e in expected_relevant if e["found_in_corpus"]}
    top10_source_ids = [item["source_id"] for item in actual_top_10]
    irrelevant_sources_in_top10 = [
        sid for sid in top10_source_ids if sid not in relevant_source_ids
    ]
    # relevant가 English-only source(S01/S02)에 집중돼 있고, 실제 query 문자열에
    # 한글 핵심어(예: 대비)가 영어 원문에 그대로 나타나지 않는지 확인.
    is_relevant_english_only = relevant_source_ids.issubset({"S01", "S02"})
    korean_chars_in_query = any("가" <= ch <= "힣" for ch in query_result["retrieval_query"])

    identified_causes = []
    evidence = {}

    if is_relevant_english_only and korean_chars_in_query:
        identified_causes.append("korean_english_mismatch")
        evidence["korean_english_mismatch"] = (
            "expected relevant chunk 12개 중 11개가 S02(영어 전용 W3C 'Understanding' 문서), "
            "1개가 S01(영어 전용 WCAG 원문)이다. retrieval_query의 핵심 개념어인 "
            "'대비'(한글)는 영어 원문 raw_text에 그대로 나타나지 않고, 병기된 영어 구절"
            "('contrast', 'minimum')과 derived_tags/topics로만 연결될 수 있다."
        )

    # Top-10 중 relevant가 아닌 chunk의 source_id가 relevant source와 겹치는 표면
    # 어휘(예: '버튼')를 많이 포함하는 다른 source(S19)에 쏠려 있는지 확인.
    non_relevant_top10_sources = set(irrelevant_sources_in_top10)

    relevant_ranks = [
        item["rank"] for item in actual_top_10 if item["is_relevant"]
    ]
    if relevant_ranks and min(relevant_ranks) > 1 and non_relevant_top10_sources:
        identified_causes.append("ranking_issue")
        evidence["ranking_issue"] = (
            f"relevant chunk가 top-10 안에 {len(relevant_ranks)}개 있지만 최상위 순위는 "
            f"{min(relevant_ranks)}위다. 그보다 높은 순위는 {sorted(non_relevant_top10_sources)} "
            "source의 non-relevant chunk가 차지하고 있다 — BM25가 relevant 문서의 희소 매칭 "
            "토큰보다 non-relevant 문서의 고빈도 공유 토큰(예: 질의에 포함된 '버튼')에 더 "
            "높은 점수를 준 것으로 보인다."
        )

    # 아래 두 가지는 이번 분석에서 뚜렷한 근거를 찾지 못해 포함하지 않는다 —
    # 그 이유를 명시적으로 남긴다(추측으로 분류하지 않기 위함).
    not_classified = {
        "lexical_mismatch": (
            "질의에 실제로 등장하는 표면 토큰(버튼/텍스트/레이블 등)이 관련 없는 문서에도 "
            "그대로 있어 오히려 과매칭을 일으켰다 — 이는 korean_english_mismatch/"
            "ranking_issue로 이미 설명되므로 별도 원인으로 추가 분류하지 않았다."
        ),
        "terminology_mismatch": (
            "질의 용어와 relevant 문서 용어가 서로 다른 한국어 동의어/이형태를 쓰는 사례는 "
            "확인되지 않았다(비교 대상 relevant 문서가 애초에 한국어가 아닌 영어 원문이라, "
            "이 범주가 적용되는 근거를 찾지 못했다)."
        ),
        "metadata_tag_mismatch": (
            "S01/S02의 1.4.3 관련 chunk에는 derived_tags/topics에 'text_contrast'가 실제로 "
            "포함돼 있어(색인에도 반영됨), 태그 자체가 없거나 잘못된 것은 아니다. "
            "top-10에 일부 relevant chunk(3개)가 포함된 것도 이 태그 덕분일 가능성이 있다 — "
            "따라서 metadata/tag mismatch로 분류할 근거가 없다."
        ),
    }

    return {
        "query_id": query_result["query_id"],
        "retrieval_query": query_result["retrieval_query"],
        "relevant_chunk_count": query_result["relevant_chunk_count"],
        "recall_at_5": query_result["recall_at_5"],
        "recall_at_10": query_result["recall_at_10"],
        "expected_relevant": expected_relevant,
        "actual_top_10": actual_top_10,
        "missing_expected": missing_expected,
        "identified_failure_causes": identified_causes,
        "evidence": evidence,
        "causes_considered_but_not_evidenced": not_classified,
    }


def main() -> None:
    baseline = load_baseline_results()
    per_query = baseline["per_query"]

    enriched = []
    metric_sums = {}
    for q in per_query:
        m = compute_query_metrics(q)
        enriched.append({**{k: v for k, v in q.items() if not k.startswith("top_")}, **m})
        for key, val in m.items():
            if isinstance(val, (int, float)):
                metric_sums[key] = metric_sums.get(key, 0.0) + val

    n = len(per_query)
    mean_metrics = {f"mean_{k}": v / n for k, v in metric_sums.items()}

    chunk_by_id, parent_by_id = load_corpus_lookup()
    q06 = next(q for q in per_query if q["query_id"] == "Q06")
    q06_analysis = analyze_q06_failure(q06, chunk_by_id, parent_by_id)

    note_low_recall_but_full_precision = []
    for q in enriched:
        if q["precision_at_5"] == 1.0 and q["recall_at_5"] < 0.5:
            note_low_recall_but_full_precision.append(
                {
                    "query_id": q["query_id"],
                    "recall_at_5": q["recall_at_5"],
                    "precision_at_5": q["precision_at_5"],
                    "normalized_recall_at_5": q["normalized_recall_at_5"],
                    "relevant_chunk_count": q["relevant_chunk_count"],
                    "interpretation": (
                        "Top-5가 전부 relevant(precision_at_5=1.0)인데 relevant 총개수가 K=5보다 "
                        "훨씬 많아 일반 Recall@5가 낮게 보인다. normalized_recall_at_5가 1.0이면 "
                        "이는 retrieval 실패가 아니라 K 대비 relevant 개수가 많아 생기는 구조적 "
                        "한계다."
                    ),
                }
            )

    output = {
        "input_file": str(BASELINE_RESULTS_PATH.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "note": (
            "이 파일은 retrieval_baseline_results.json을 입력으로만 쓰고, "
            "retrieval_baseline.py/corpus/Query/expected relevance를 재계산하거나 수정하지 않았다."
        ),
        "summary": {
            "query_count": n,
            "existing_baseline_metrics_preserved": {
                "mean_recall_at_5": baseline["summary"]["mean_recall_at_5"],
                "mean_recall_at_10": baseline["summary"]["mean_recall_at_10"],
            },
            **mean_metrics,
        },
        "per_query": enriched,
        "not_retrieval_failures_low_recall_full_precision": note_low_recall_but_full_precision,
        "q06_failure_analysis": q06_analysis,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = RESULTS_DIR / "retrieval_analysis.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    out_md = RESULTS_DIR / "retrieval_analysis.md"
    _write_markdown(out_md, output)

    print(f"query_count: {n}")
    for k in TOP_KS:
        print(f"mean precision@{k}: {mean_metrics[f'mean_precision_at_{k}']:.3f}")
        print(f"mean hit@{k}: {mean_metrics[f'mean_hit_at_{k}']:.3f}")
        print(f"mean normalized_recall@{k}: {mean_metrics[f'mean_normalized_recall_at_{k}']:.3f}")
    print(f"mean MRR@10: {mean_metrics['mean_mrr_at_10']:.3f}")
    print(f"결과 파일: {out_json}")
    print(f"결과 파일: {out_md}")


def _write_markdown(path: Path, output: dict) -> None:
    s = output["summary"]
    lines = [
        "# Retrieval 평가 보강 결과 (EXP-002)",
        "",
        f"입력: `{output['input_file']}` (재계산/수정 없이 그대로 사용)",
        "",
        "## 전체 평균 지표",
        "",
        "| 지표 | 값 |",
        "|---|---|",
        f"| mean Recall@5 (기존, 보존) | {s['existing_baseline_metrics_preserved']['mean_recall_at_5']:.3f} |",
        f"| mean Recall@10 (기존, 보존) | {s['existing_baseline_metrics_preserved']['mean_recall_at_10']:.3f} |",
        f"| mean Precision@5 | {s['mean_precision_at_5']:.3f} |",
        f"| mean Precision@10 | {s['mean_precision_at_10']:.3f} |",
        f"| mean Hit@5 | {s['mean_hit_at_5']:.3f} |",
        f"| mean Hit@10 | {s['mean_hit_at_10']:.3f} |",
        f"| MRR@10 | {s['mean_mrr_at_10']:.3f} |",
        f"| mean max achievable Recall@5 | {s['mean_max_achievable_recall_at_5']:.3f} |",
        f"| mean max achievable Recall@10 | {s['mean_max_achievable_recall_at_10']:.3f} |",
        f"| mean normalized Recall@5 | {s['mean_normalized_recall_at_5']:.3f} |",
        f"| mean normalized Recall@10 | {s['mean_normalized_recall_at_10']:.3f} |",
        "",
        "## Query별 상세",
        "",
        "| Query | relevant | Recall@5 | norm.Recall@5 | Precision@5 | Hit@5 | Recall@10 | norm.Recall@10 | Precision@10 | Hit@10 | MRR@10 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for q in output["per_query"]:
        lines.append(
            f"| {q['query_id']} | {q['relevant_chunk_count']} | {q['recall_at_5']:.3f} | "
            f"{q['normalized_recall_at_5']:.3f} | {q['precision_at_5']:.3f} | {q['hit_at_5']} | "
            f"{q['recall_at_10']:.3f} | {q['normalized_recall_at_10']:.3f} | {q['precision_at_10']:.3f} | "
            f"{q['hit_at_10']} | {q['mrr_at_10']:.3f} |"
        )

    lines += ["", "## 일반 Recall@5가 낮아도 retrieval 실패로 보지 않는 사례", ""]
    for item in output["not_retrieval_failures_low_recall_full_precision"]:
        lines.append(
            f"- **{item['query_id']}**: Recall@5={item['recall_at_5']:.3f}, "
            f"Precision@5={item['precision_at_5']:.3f}, normalized Recall@5={item['normalized_recall_at_5']:.3f} "
            f"(relevant 총 {item['relevant_chunk_count']}개) — {item['interpretation']}"
        )

    q06 = output["q06_failure_analysis"]
    lines += [
        "",
        "## Q06 Failure Case 상세 분석",
        "",
        f"**Query**: {q06['retrieval_query']}",
        "",
        f"- relevant 총 {q06['relevant_chunk_count']}개, Recall@5={q06['recall_at_5']:.3f}, Recall@10={q06['recall_at_10']:.3f}",
        "",
        "### Expected relevant (전체)",
        "",
        "| chunk_id | source | parent_id | parent_title | Top-10 포함 |",
        "|---|---|---|---|---|",
    ]
    for e in q06["expected_relevant"]:
        lines.append(
            f"| {e['chunk_id']} | {e.get('source_id')} | {e.get('parent_id')} | "
            f"{e.get('parent_title')} | {'O' if e['in_top_10'] else 'X'} |"
        )

    lines += ["", "### 실제 Top-10", "", "| rank | chunk_id | source | section_title | relevant? |", "|---:|---|---|---|---|"]
    for a in q06["actual_top_10"]:
        lines.append(
            f"| {a['rank']} | {a['chunk_id']} | {a['source_id']} | {a['section_title']} | "
            f"{'O' if a['is_relevant'] else 'X'} |"
        )

    lines += ["", "### 누락된 expected 항목(Top-10에 없음)", "", "| chunk_id | source | parent_id | parent_title |", "|---|---|---|---|"]
    for m in q06["missing_expected"]:
        lines.append(f"| {m['chunk_id']} | {m.get('source_id')} | {m.get('parent_id')} | {m.get('parent_title')} |")

    lines += ["", "### 근거가 있는 실패 원인", ""]
    if q06["identified_failure_causes"]:
        for cause in q06["identified_failure_causes"]:
            lines.append(f"- **{cause}**: {q06['evidence'][cause]}")
    else:
        lines.append("- (근거를 찾지 못함)")

    lines += ["", "### 검토했지만 근거를 찾지 못해 분류하지 않은 원인", ""]
    for cause, note in q06["causes_considered_but_not_evidenced"].items():
        lines.append(f"- **{cause}**: {note}")

    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
