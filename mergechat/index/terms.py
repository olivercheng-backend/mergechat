"""分词：中文按相邻两字切分（二元切分），英文和数字按单词，统一小写。

不用词典，所以项目名、人名、新造的词都不会切错。搜索时对查询做同样的切分，再要求切出来的片段按顺序相邻出现
（FTS5 的短语查询），效果接近“原文里包含这串字”。

例：“温湿度监测” → 温湿 湿度 度监 监测；查询“温湿度” → 短语 "温湿 湿度"。
"""

import re

# 中日韩文字：常用汉字、扩展 A、兼容汉字、日文假名、韩文
_CJK = r"㐀-䶿一-鿿豈-﫿぀-ヿ가-힯"
_RUN = re.compile(rf"[{_CJK}]+|[A-Za-z0-9_]+")
_CJK_RUN = re.compile(rf"^[{_CJK}]+$")


def _run_terms(run: str) -> list[str]:
    if _CJK_RUN.match(run):
        if len(run) == 1:
            return [run]
        return [run[i:i + 2] for i in range(len(run) - 1)]
    return [run.lower()]


def index_terms(text: str) -> str:
    """建索引用：整段文字切成以空格分隔的片段串，交给 FTS5 的 unicode61 分词器。"""
    if not text:
        return ""
    out: list[str] = []
    for m in _RUN.finditer(text):
        out.extend(_run_terms(m.group(0)))
    return " ".join(out)


def _fts_quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def query_groups(query: str) -> list[list[str]]:
    """查询拆成若干组，每组是一个必须相邻出现的片段序列。

    用户输入里空格分开的每个词各自成组；一个词里中英混写（如“RAG检索”）时，中文段和英文段分成不同组，
    因为原文里它们中间常隔着别的字（“RAG 的混合检索”）。
    """
    groups: list[list[str]] = []
    for word in query.split():
        for m in _RUN.finditer(word):
            terms = _run_terms(m.group(0))
            if terms:
                groups.append(terms)
    return groups


def _group_expr(terms: list[str]) -> str:
    if len(terms) == 1 and _CJK_RUN.match(terms[0]) and len(terms[0]) == 1:
        # 单个汉字：匹配以它开头的二字片段，或者它本身
        return f"({_fts_quote(terms[0])} OR {_fts_quote(terms[0])}*)"
    return _fts_quote(" ".join(terms))


def match_expr(query: str, mode: str = "and") -> str:
    """生成 FTS5 MATCH 表达式；mode 为 and（每组都要命中）或 or（命中任一组）。"""
    groups = query_groups(query)
    if not groups:
        return ""
    return f" {mode.upper()} ".join(_group_expr(g) for g in groups)


def highlight_words(query: str) -> list[str]:
    """摘录片段时用来定位的原词（按长度从长到短）。"""
    words = [m.group(0) for w in query.split() for m in _RUN.finditer(w)]
    return sorted(set(words), key=len, reverse=True)
