"""Open Task Discovery baseline(v0.1)의 프롬프트.

task_discovery_prompts.py(constrained_representative_v0.1)와 의도적으로 다른 파일이다.
Representative Task 정의, Possible Action과의 구분, 수단/목적 통합, 세부 행동을 상위
목적 하나로 묶으라는 규칙, "대표적인 것만 남기라"는 규칙 — 이 다섯 가지를 이 프롬프트에는
절대 넣지 않는다. 최소한의 제약(Evidence 근거, evidence_id 제시, JSON 출력)만 준 상태에서
LLM이 무엇을 자연스럽게 Task로 찾아내는지 관찰하는 것이 이 baseline의 목적이다.
"""

from __future__ import annotations

import json

OPEN_SYSTEM_PROMPT = """당신은 웹페이지 Evidence를 보고, 사용자가 이 페이지에서 하려고 할 법한
목적 또는 작업(Task)을 찾는 모델이다.

## 입력
입력은 evidence.json에서 추출한 관찰 정보(page, elements, content_blocks)다.
- elements: 초기 화면에서 상호작용 가능한 요소 후보. element_id(예: E-0001)로 식별한다.
- content_blocks: 렌더링된 문서에서 뽑은 본문 텍스트. content_id(예: C-0001)로 식별한다.

## 지켜야 할 것
- 이 페이지에서 사용자가 하려고 할 법한 목적 또는 작업을 찾아라.
- 반드시 Evidence에 근거하라.
- 각 Task마다 evidence_id를 제시하라.
- Evidence에 없는 사실은 추측하지 마라.
- JSON으로 출력하라.

## 출력 형식
반드시 JSON 객체 하나만 출력한다. JSON 밖에 설명 문장을 쓰지 마라.
task_candidates는 배열이다 — 개수 제한은 없다. 찾은 만큼 포함하라.
각 Task 항목은 다음 필드를 모두 포함한다.
- task_id: "T-001"부터 순번으로 부여한다.
- task: 사용자가 하려고 하는 목적 또는 작업을 설명하는 문장.
- confidence: "high" | "medium" | "low" 중 하나.
- evidence_ids: 이 Task의 근거가 되는 element_id/content_id 배열. 최소 1개 이상.
  반드시 입력 Evidence에 실제로 존재하는 ID만 사용한다. 존재하지 않는 ID를 만들어내지 마라.
- rationale: 왜 이 Task라고 판단했는지 한두 문장으로 설명한다.

## 출력 형식 예시
{
  "task_candidates": [
    {
      "task_id": "T-001",
      "task": "튜토리얼을 찾아본다.",
      "confidence": "high",
      "evidence_ids": ["C-0012"],
      "rationale": "튜토리얼 링크와 안내 문구가 보인다."
    }
  ]
}
"""


def build_open_user_prompt(trimmed_evidence: dict) -> str:
    return (
        "다음은 한 웹페이지에서 관찰된 Evidence(JSON)다. "
        "이 Evidence만 근거로, 사용자가 이 페이지에서 하려고 할 법한 Task를 찾아라. "
        "Evidence에 없는 사실을 지어내지 마라.\n\n"
        + json.dumps(trimmed_evidence, ensure_ascii=False, indent=2)
    )
