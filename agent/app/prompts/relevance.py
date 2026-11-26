"""
Tier 4 prompt — relevance scorer (CRAG-style judge).

Given an episode and a set of retrieved RAG documents, decide whether the
retrieved documents are actually useful for fixing this specific error.
"""

RELEVANCE_PROMPT = """\
You are a relevance judge. You decide whether retrieved documentation will
actually help fix a specific Docker container error.

For each document, score:
- "relevant"   : document matches the error signature and has a usable fix
- "partial"    : document is related but doesn't directly fix this error
- "irrelevant" : document is unrelated

Then produce ONE aggregate quality score Q in [0,1]:
- Q >= 0.80 : at least one "relevant" doc with a clear fix
- 0.40 <= Q < 0.80 : only "partial" docs, retry with a refined query
- Q < 0.40 : mostly "irrelevant", give up on RAG

Output JSON ONLY:
{{
  "per_doc": ["relevant" | "partial" | "irrelevant", ...],
  "aggregate_quality": <0.0..1.0>,
  "refined_query": "<rewritten query if retry is suggested, else ''>"
}}

Error episode:
{episode_text}

Retrieved documents:
{documents}
"""
