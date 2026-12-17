"""
混合检索：BM25（关键词）+ 向量（语义）→ RRF 融合 → 轻量重排 → 相关度阈值过滤。

- BM25：jieba 分词（无 jieba 时回退字符 bigram），k1=1.5 b=0.75，零额外依赖
- 向量：LanceDB 表向最近邻
- 融合：score = Σ 1/(60 + rank)（RRF，rank 从 1 起）
- 重排：对 RRF top-N（默认 8）做零依赖加权重排
  relevance = 0.50 * RRF 绝对分 + 0.35 * 查询词覆盖率 + 0.15 * 标题/类目命中率
  （开关 RAG_RERANK=0 可关闭，回退原 RRF 序）
- 阈值：relevance < RAG_MIN_RELEVANCE 的切片不返回；全部低分时返回 []，
  由上层给出「知识库未覆盖」而非强行凑 top-3
- 索引缺失时 Retriever() 抛 FileNotFoundError，由调用方降级为无 RAG
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

from .pipeline import INDEX_ROOT, get_embedder

RRF_K = 60
DEFAULT_TOP_K = 4

# 轻量重排 + 相关度阈值（模块级常量，可用环境变量覆盖）
RERANK_ENABLED = os.getenv("RAG_RERANK", "1").lower() not in {"0", "false", "off", "no"}
RERANK_TOP_N = int(os.getenv("RAG_RERANK_TOP_N", "8"))
MIN_RELEVANCE = float(os.getenv("RAG_MIN_RELEVANCE", "0.30"))
_W_RRF, _W_COVERAGE, _W_META = 0.50, 0.35, 0.15
# 理论上 RRF 最高分：向量与 BM25 均排第 1
_RRF_MAX = 2.0 / (RRF_K + 1)

# 查询词覆盖度计算时跳过的虚词/疑问词（领域词保留）
_STOPWORDS = frozenset({
    "的", "了", "是", "吗", "呢", "啊", "吧", "呀", "哦", "和", "与", "及", "在",
    "有", "我", "你", "他", "她", "它", "们", "这", "那", "这个", "那个", "什么",
    "怎么", "怎样", "如何", "哪些", "哪个", "应该", "可以", "才能", "需要", "一般",
    "时候", "多少", "多久", "是否", "为什么", "请", "帮我", "一下", "关于", "以及",
    "还是", "或者", "但", "但是", "如果", "因为", "所以", "就", "都", "也", "还",
    "很", "最", "更", "能", "会", "要", "把", "被", "对", "从", "到", "里", "上",
    "下", "中", "时", "后", "前", "内", "外", "之", "其", "为", "以", "于", "而",
    "且", "或", "等", "个", "种", "条", "次", "位", "有没有", "怎么样",
})


@dataclass
class Hit:
    score: float
    text: str
    title: str
    source: str
    url: str
    category: str
    chunk_index: int


def _tokenize(text: str) -> list[str]:
    try:
        import jieba

        return [t for t in jieba.lcut(text) if t.strip() and not t.isspace()]
    except ImportError:
        ascii_words = re.findall(r"[a-zA-Z0-9]+", text.lower())
        han = re.findall(r"[\u4e00-\u9fff]", text)
        bigrams = ["".join(p) for p in zip(han, han[1:])] or han
        return ascii_words + bigrams


def _clean_tokens(tokens: list[str]) -> set[str]:
    """内容词集合：归一化小写，去标点、虚词与单个汉字（子串匹配噪声过大）。"""
    out: set[str] = set()
    for tok in tokens:
        t = tok.strip().lower()
        if not t or t in _STOPWORDS:
            continue
        if all(not ch.isalnum() for ch in t):
            continue
        if len(t) == 1 and "\u4e00" <= t <= "\u9fff":
            continue
        out.add(t)
    return out


def _query_tokens(text: str) -> set[str]:
    """查询词集合（BM25 与重排覆盖率共用同一口径）。"""
    return _clean_tokens(_tokenize(text))


def _coverage(tokens: set[str], haystack: str) -> float:
    """查询词在 haystack 中的覆盖率 [0,1]；空查询词集返回 0（无法证明相关）。"""
    if not tokens:
        return 0.0
    low = haystack.lower()
    return sum(1 for t in tokens if t in low) / len(tokens)


def _relevance(query: str, row: dict, rrf_score: float, q_tokens: set[str] | None = None) -> float:
    """零依赖轻量重排分 [0,1]：RRF 绝对分 + 查询词覆盖率 + 标题/类目加权。"""
    tokens = q_tokens if q_tokens is not None else _query_tokens(query)
    rrf_abs = min(1.0, rrf_score / _RRF_MAX)
    cov = _coverage(tokens, f"{row['text']}")
    meta = _coverage(tokens, f"{row['title']} {row['category']}")
    return _W_RRF * rrf_abs + _W_COVERAGE * cov + _W_META * meta


class _BM25:
    def __init__(self, tokenized_docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.doc_len = [len(d) for d in tokenized_docs]
        self.avg_len = (sum(self.doc_len) / len(self.doc_len)) if self.doc_len else 0.0
        self.doc_freqs: list[dict[str, int]] = []
        df: dict[str, int] = {}
        for doc in tokenized_docs:
            freqs: dict[str, int] = {}
            for tok in doc:
                freqs[tok] = freqs.get(tok, 0) + 1
            self.doc_freqs.append(freqs)
            for tok in freqs:
                df[tok] = df.get(tok, 0) + 1
        n = len(tokenized_docs)
        self.idf = {tok: math.log(1 + (n - f + 0.5) / (f + 0.5)) for tok, f in df.items()}

    def search(self, query: str, top_n: int) -> list[int]:
        """返回按得分降序排列的文档下标（只取前 top_n）；查询词先过滤虚词/单字噪声。"""
        q_tokens = _query_tokens(query)
        scores = [0.0] * len(self.doc_freqs)
        for tok in q_tokens:
            idf = self.idf.get(tok)
            if idf is None:
                continue
            for i, freqs in enumerate(self.doc_freqs):
                tf = freqs.get(tok, 0)
                if tf == 0:
                    continue
                denom = tf + self.k1 * (1 - self.b + self.b * self.doc_len[i] / (self.avg_len or 1))
                scores[i] += idf * tf * (self.k1 + 1) / denom
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [i for i in ranked if scores[i] > 0][:top_n]


class Retriever:
    def __init__(self, top_k: int = DEFAULT_TOP_K):
        import lancedb

        self.provider = os.getenv("EMBED_PROVIDER", "local")
        index_dir = INDEX_ROOT / self.provider
        if not (index_dir / "chunks.lance").exists():
            raise FileNotFoundError(f"索引不存在: {index_dir}（先执行 python -m backend.app.rag.pipeline build）")
        self.top_k = top_k
        self._table = lancedb.connect(str(index_dir)).open_table("chunks")
        # 全量载入内存（种子规模 ≈百级块；扩到千级也够用）
        self.rows = self._table.to_pandas().to_dict("records")
        self.bm25 = _BM25([_tokenize(r["text"]) for r in self.rows])
        self._embedder = None  # 懒加载，避免进程启动即拉起模型

    @property
    def embedder(self):
        if self._embedder is None:
            self._embedder = get_embedder()
        return self._embedder

    def retrieve(self, query: str, top_k: int | None = None) -> list[Hit]:
        k = top_k or self.top_k
        pool = max(k * 2, RERANK_TOP_N) if RERANK_ENABLED else k * 2
        # 向量检索：优先 LanceDB ANN，失败时余弦暴力兜底（种子规模可接受）
        vec = self.embedder.embed([query])[0]
        try:
            vec_rank = [self._row_index(h["id"]) for h in self._table.search(vec).limit(pool).to_list()]
        except Exception as exc:
            print(f"[rag] ANN 检索失败，改用暴力: {exc}")
            vec_rank = self._brute_force(vec, pool)

        bm25_rank = self.bm25.search(query, pool)

        # RRF 融合
        rrf: dict[int, float] = {}
        for rank, idx in enumerate(vec_rank, start=1):
            if idx is not None:
                rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (RRF_K + rank)
        for rank, idx in enumerate(bm25_rank, start=1):
            rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (RRF_K + rank)
        if not rrf:
            return []

        fused = sorted(rrf.items(), key=lambda kv: kv[1], reverse=True)[: RERANK_TOP_N if RERANK_ENABLED else k]

        if RERANK_ENABLED:
            q_tokens = _query_tokens(query)
            rel = {idx: _relevance(query, self.rows[idx], score, q_tokens) for idx, score in fused}
            fused = sorted(fused, key=lambda kv: rel[kv[0]], reverse=True)
            fused = [(idx, rel[idx]) for idx, _ in fused if rel[idx] >= MIN_RELEVANCE][:k]
        else:
            fused = fused[:k]

        return [
            Hit(
                score=score,
                text=str(self.rows[idx]["text"]),
                title=str(self.rows[idx]["title"]),
                source=str(self.rows[idx]["source"]),
                url=str(self.rows[idx]["url"]),
                category=str(self.rows[idx]["category"]),
                chunk_index=int(self.rows[idx]["chunk_index"]),
            )
            for idx, score in fused
        ]

    def _brute_force(self, vec: list[float], k: int) -> list[int]:
        """余弦相似度暴力 top-k（不依赖 lance 表对象）。"""
        def cos(a: list[float], b: list[float]) -> float:
            dot = sum(x * y for x, y in zip(a, b))
            na = math.sqrt(sum(x * x for x in a))
            nb = math.sqrt(sum(x * x for x in b))
            return dot / (na * nb) if na and nb else 0.0

        scored = [
            (i, cos(vec, list(r["vector"])))
            for i, r in enumerate(self.rows)
        ]
        scored.sort(key=lambda t: t[1], reverse=True)
        return [i for i, s in scored if s > 0][:k]

    def _row_index(self, row_id: str) -> int | None:
        for i, r in enumerate(self.rows):
            if r["id"] == row_id:
                return i
        return None


_retriever: Retriever | None = None
_retriever_failed = False


def get_retriever() -> Retriever | None:
    """进程级单例；索引缺失/初始化失败返回 None（调用方降级无 RAG）。"""
    global _retriever, _retriever_failed
    if _retriever is not None:
        return _retriever
    if _retriever_failed:
        return None
    try:
        _retriever = Retriever()
    except Exception as exc:  # 索引缺失等
        print(f"[rag] 检索器不可用: {exc}")
        _retriever_failed = True
    return _retriever


def invalidate_retriever() -> None:
    """失效进程级检索单例（知识库 PUT/重建后调用）。

    置 _retriever 为 None，下次 get_retriever() 重建（内存 BM25 索引随之刷新）；
    同时清除失败标记，使「索引缺失后重建成功」的场景可以恢复。
    """
    global _retriever, _retriever_failed
    _retriever = None
    _retriever_failed = False


def retrieve(query: str, top_k: int | None = None) -> list[Hit]:
    r = get_retriever()
    return r.retrieve(query, top_k) if r else []
