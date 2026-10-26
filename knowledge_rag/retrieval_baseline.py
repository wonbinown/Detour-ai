"""DETOUR UX Knowledge RAG corpus용 retrieval baseline (v0.1).

목적: data/DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip 안의
knowledge_chunks.jsonl(154개 child)을 대상으로, retrieval_test_cases.json에
이미 있는 10개 synthetic Query를 그대로 실행해 Top-5/Top-10과
Recall@5/Recall@10을 기록한다.

이 스크립트는 corpus(zip 내부 파일)를 전혀 수정하지 않는다 — zipfile로
읽기만 하고, 디스크에 영구 추출하지 않는다. 결과는 별도 파일
(knowledge_rag/results/retrieval_baseline_results.{json,md})에만 쓴다.

범위 밖(의도적으로 하지 않음):
  - Recommendation 생성(LLM이 근거를 조합해 조언 문장을 만드는 것)
  - LangGraph 등 오케스트레이션 프레임워크
  - 새로운 corpus 수집(원문 재수집/재크롤링)
  - Dense embedding(예: intfloat/multilingual-e5-small) — 코퍼스가 이
    모델의 tokenizer로 준비돼 있어 원래 의도된 방식으로 보이지만, 이
    환경의 디스크 여유 공간이 8.7GB뿐이라 torch/transformers 설치를
    피하고 순수 어휘 기반(BM25) baseline만 구현했다. 이는 알려진 한계다
    (아래 "알려진 한계" 참고).

Retrieval 대상 텍스트: 각 child의 section_title + derived_tags + topics +
raw_text를 이어붙인 것. raw_text만이 아니라 이렇게 붙이는 이유는
BM25가 순수 어휘 매칭이라, corpus가 이미 갖고 있는 영어 키워드성
메타데이터(derived_tags/topics)를 붙여야 한국어 Query의 영어 병기 구간과
매칭될 여지가 생기기 때문이다 — 원문 자체를 바꾸는 게 아니라 검색
인덱스에만 쓰는 파생 필드다.

알려진 한계:
  - 토크나이저가 형태소 분석을 하지 않는다. 한글 음절 연속 구간을 통짜
    토큰으로 취급한다(예: "링크의"와 "링크"는 다른 토큰). 조사가 붙은
    한국어 질의와 원문 사이의 매칭을 놓칠 수 있다.
  - BM25는 어휘 매칭이라 한국어 Query와 영어 전용 source(S01/S02/S07/S12)
    사이의 의미적 연결은 Query에 병기된 영어 구절과 derived_tags/topics
    영어 키워드에 의존한다. 동의어/의역은 못 잡는다.
  - 이 두 한계는 baseline의 실제 성능(특히 S01/S02처럼 영어 전용
    source를 겨냥한 Query의 Recall)에 직접 반영된다 — 결과를 그대로
    기록하고 해석을 덧붙이지 않는다.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from rank_bm25 import BM25Okapi

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORPUS_ZIP = PROJECT_ROOT / "data" / "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus.zip"
CORPUS_DIR_IN_ZIP = "DETOUR_UX_Knowledge_RAG_v01_minimum_corpus"

RESULTS_DIR = Path(__file__).resolve().parent / "results"

TOP_KS = (5, 10)

_TOKEN_RE = re.compile(r"[a-z0-9]+|[가-힣]+")


def tokenize(text: str) -> list[str]:
    """소문자 라틴/숫자 연속 구간과 한글 음절 연속 구간을 토큰으로 뽑는다.
    형태소 분석은 하지 않는다 — 위 모듈 docstring의 "알려진 한계" 참고."""
    return _TOKEN_RE.findall(text.lower())


def _read_jsonl_from_zip(zf: zipfile.ZipFile, name: str) -> list[dict]:
    raw = zf.read(f"{CORPUS_DIR_IN_ZIP}/{name}").decode("utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _read_json_from_zip(zf: zipfile.ZipFile, name: str) -> dict:
    raw = zf.read(f"{CORPUS_DIR_IN_ZIP}/{name}").decode("utf-8")
    return json.loads(raw)


@dataclass
class Corpus:
    chunks: list[dict]
    parents: list[dict]
    test_cases: list[dict]
    chunk_by_id: dict = field(default_factory=dict)
    parent_by_id: dict = field(default_factory=dict)

    @classmethod
    def load(cls, zip_path: Path) -> "Corpus":
        if not zip_path.exists():
            raise FileNotFoundError(f"corpus zip을 찾을 수 없습니다: {zip_path}")
        with zipfile.ZipFile(zip_path) as zf:
            chunks = _read_jsonl_from_zip(zf, "knowledge_chunks.jsonl")
            parents = _read_jsonl_from_zip(zf, "knowledge_parents.jsonl")
            test_cases = _read_json_from_zip(zf, "retrieval_test_cases.json")["cases"]
        corpus = cls(chunks=chunks, parents=parents, test_cases=test_cases)
        corpus.chunk_by_id = {c["chunk_id"]: c for c in chunks}
        corpus.parent_by_id = {p["parent_id"]: p for p in parents}
        return corpus


def build_index(corpus: Corpus) -> tuple[BM25Okapi, list[str]]:
    """chunk_id 순서를 고정한 뒤(index 순서), 같은 순서로 토큰화된 문서
    리스트를 만들어 BM25Okapi를 학습시킨다."""
    chunk_ids = [c["chunk_id"] for c in corpus.chunks]
    documents = []
    for c in corpus.chunks:
        searchable = " ".join(
            [
                c.get("section_title") or "",
                " ".join(c.get("derived_tags") or []),
                " ".join(c.get("topics") or []),
                c.get("raw_text") or "",
            ]
        )
        documents.append(tokenize(searchable))
    return BM25Okapi(documents), chunk_ids


def expand_chunk(corpus: Corpus, chunk_id: str) -> dict:
    """child -> parent -> related_parent_ids로 확장한다. 요구된 확장
    경로가 실제로 동작하는지 결과에 그대로 남기기 위한 함수다."""
    chunk = corpus.chunk_by_id[chunk_id]
    parent_id = chunk["parent_id"]
    parent = corpus.parent_by_id.get(parent_id)
    related_parent_ids = chunk.get("related_parent_ids") or []
    related_parents = [
        {
            "parent_id": pid,
            "section_title": corpus.parent_by_id[pid]["section_title"],
            "source_id": corpus.parent_by_id[pid]["source_id"],
        }
        for pid in related_parent_ids
        if pid in corpus.parent_by_id
    ]
    return {
        "chunk_id": chunk_id,
        "section_title": chunk.get("section_title"),
        "source_id": chunk.get("source_id"),
        "parent": (
            {
                "parent_id": parent_id,
                "section_title": parent["section_title"] if parent else None,
                "source_id": parent["source_id"] if parent else None,
            }
        ),
        "related_parent_ids": related_parent_ids,
        "related_parents": related_parents,
    }


def ground_truth_chunk_ids(case: dict) -> set[str]:
    ids: set[str] = set()
    for sec in case["expected_relevant_sections"]:
        ids.update(sec["relevant_chunk_ids"])
    return ids


def recall_at_k(ranked_chunk_ids: list[str], relevant_ids: set[str], k: int) -> float:
    if not relevant_ids:
        return 0.0
    topk = set(ranked_chunk_ids[:k])
    return len(topk & relevant_ids) / len(relevant_ids)


def run_query(bm25: BM25Okapi, chunk_ids: list[str], query_text: str) -> list[str]:
    scores = bm25.get_scores(tokenize(query_text))
    order = sorted(range(len(chunk_ids)), key=lambda i: scores[i], reverse=True)
    return [chunk_ids[i] for i in order]


def main() -> None:
    corpus = Corpus.load(CORPUS_ZIP)
    assert len(corpus.chunks) == 154, f"child 개수가 154가 아닙니다: {len(corpus.chunks)}"
    assert len(corpus.parents) == 89, f"parent 개수가 89가 아닙니다: {len(corpus.parents)}"
    assert len(corpus.test_cases) == 10, f"Query 개수가 10이 아닙니다: {len(corpus.test_cases)}"

    bm25, chunk_ids = build_index(corpus)

    per_query_results = []
    recall_sums = {k: 0.0 for k in TOP_KS}

    for case in corpus.test_cases:
        query_id = case["query_id"]
        query_text = case["retrieval_query"]
        relevant_ids = ground_truth_chunk_ids(case)

        ranked = run_query(bm25, chunk_ids, query_text)

        topk_expanded = {
            f"top_{k}": [expand_chunk(corpus, cid) for cid in ranked[:k]] for k in TOP_KS
        }
        recalls = {f"recall_at_{k}": recall_at_k(ranked, relevant_ids, k) for k in TOP_KS}
        for k in TOP_KS:
            recall_sums[k] += recalls[f"recall_at_{k}"]

        per_query_results.append(
            {
                "query_id": query_id,
                "retrieval_query": query_text,
                "relevant_chunk_ids": sorted(relevant_ids),
                "relevant_chunk_count": len(relevant_ids),
                **topk_expanded,
                **recalls,
            }
        )

    n = len(corpus.test_cases)
    summary = {
        "corpus_chunk_count": len(corpus.chunks),
        "corpus_parent_count": len(corpus.parents),
        "query_count": n,
        "retrieval_method": "BM25Okapi (rank_bm25), lexical tokenizer (no morphological analysis)",
        "indexed_fields": ["section_title", "derived_tags", "topics", "raw_text"],
        **{f"mean_recall_at_{k}": recall_sums[k] / n for k in TOP_KS},
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = RESULTS_DIR / "retrieval_baseline_results.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "per_query": per_query_results}, f, ensure_ascii=False, indent=2)

    out_md = RESULTS_DIR / "retrieval_baseline_results.md"
    _write_markdown_summary(out_md, summary, per_query_results)

    print(f"corpus: {summary['corpus_chunk_count']} chunks, {summary['corpus_parent_count']} parents")
    print(f"queries: {summary['query_count']}")
    for k in TOP_KS:
        print(f"mean Recall@{k}: {summary[f'mean_recall_at_{k}']:.3f}")
    print(f"결과 파일: {out_json}")
    print(f"결과 파일: {out_md}")


def _write_markdown_summary(path: Path, summary: dict, per_query_results: list[dict]) -> None:
    lines = [
        "# Retrieval Baseline 결과 (BM25)",
        "",
        f"- corpus: child {summary['corpus_chunk_count']}개, parent {summary['corpus_parent_count']}개",
        f"- 실행한 Query: {summary['query_count']}개 (retrieval_test_cases.json 원본 그대로)",
        f"- 검색 방식: {summary['retrieval_method']}",
        f"- 인덱싱한 필드: {', '.join(summary['indexed_fields'])}",
        "",
        f"| 지표 | 값 |",
        f"|---|---|",
    ]
    for k in TOP_KS:
        lines.append(f"| mean Recall@{k} | {summary[f'mean_recall_at_{k}']:.3f} |")
    lines += ["", "## Query별 결과", "", "| query_id | relevant 개수 | Recall@5 | Recall@10 |", "|---|---:|---:|---:|"]
    for r in per_query_results:
        lines.append(
            f"| {r['query_id']} | {r['relevant_chunk_count']} | {r['recall_at_5']:.3f} | {r['recall_at_10']:.3f} |"
        )
    lines += [
        "",
        "각 Query의 Top-5/Top-10 chunk_id, 그 parent, related_parent_ids 전체 목록은",
        "`retrieval_baseline_results.json`에 있다.",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
