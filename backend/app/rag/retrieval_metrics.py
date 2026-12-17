"""
RAG 检索指标自测：Hit@1 / Hit@3 / Hit@5 / MRR。

- 期望答案集直接沿用 `selftest.CASES`（查询, 期望分类），不另造数据
- 相关性判定：命中片段 category == 期望分类（与 selftest 口径一致）
- 评测对象是当前检索管线（BM25+向量 RRF → 轻量重排 → 相关度阈值）

用法（项目根目录）：
  python -m backend.app.rag.retrieval_metrics
"""

from __future__ import annotations

import sys

from .retrieve import MIN_RELEVANCE, RERANK_ENABLED, RERANK_TOP_N, Retriever
from .selftest import CASES

EVAL_K = 5

# 阈值拒答对照（明显不属于店铺运营知识库的问题，用来验证低分全过滤 → 空结果）
REJECT_QUERIES: list[str] = [
    "今天天气怎么样",
    "帮我写一首关于春天的诗",
    "如何做红烧肉",
    "你好",
    "Python 怎么读取文件",
]


def evaluate(retriever: Retriever, k: int = EVAL_K) -> list[dict]:
    rows: list[dict] = []
    for query, expected in CASES:
        hits = retriever.retrieve(query, top_k=k)
        first = next((rank for rank, h in enumerate(hits, 1) if h.category == expected), None)
        rows.append({
            "query": query,
            "expected": expected,
            "returned": len(hits),
            "first_rank": first,
            "hit1": int(first == 1),
            "hit3": int(first is not None and first <= 3),
            "hit5": int(first is not None and first <= 5),
            "rr": (1.0 / first) if first else 0.0,
            "top_cats": [h.category for h in hits],
        })
    return rows


def main() -> int:
    try:
        retriever = Retriever()
    except FileNotFoundError as exc:
        print(f"[fail] {exc}", file=sys.stderr)
        return 1

    rows = evaluate(retriever)
    n = len(rows)
    hit1 = sum(r["hit1"] for r in rows) / n
    hit3 = sum(r["hit3"] for r in rows) / n
    hit5 = sum(r["hit5"] for r in rows) / n
    mrr = sum(r["rr"] for r in rows) / n
    non_empty = sum(1 for r in rows if r["returned"] > 0) / n

    print(
        f"配置: rerank={'on' if RERANK_ENABLED else 'off'} "
        f"top_n={RERANK_TOP_N} min_relevance={MIN_RELEVANCE:.2f} eval_k={EVAL_K}"
    )
    print(f"{'#':>2}  {'Hit@1':>5} {'Hit@3':>5} {'Hit@5':>5} {'RR':>5}  {'rank':>4}  query")
    for i, r in enumerate(rows, 1):
        rank = str(r["first_rank"]) if r["first_rank"] else "-"
        print(
            f"{i:>2}  {r['hit1']:>5} {r['hit3']:>5} {r['hit5']:>5} {r['rr']:>5.2f}  {rank:>4}  {r['query']}"
        )
        print(f"      expected={r['expected']} returned={r['returned']} top={r['top_cats']}")

    print()
    print(f"Hit@1 = {hit1:.1%}  Hit@3 = {hit3:.1%}  Hit@5 = {hit5:.1%}  MRR = {mrr:.3f}  "
          f"返回非空率 = {non_empty:.0%}  (n={n})")

    rejected = sum(1 for q in REJECT_QUERIES if not retriever.retrieve(q))
    print(f"阈值拒答复核: {rejected}/{len(REJECT_QUERIES)} 条域外问题返回空结果 "
          f"({rejected / len(REJECT_QUERIES):.0%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
