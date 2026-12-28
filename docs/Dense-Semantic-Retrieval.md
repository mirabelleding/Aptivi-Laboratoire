# Dense Semantic Retrieval

## Design Rationale

Open-ended screening answers are authored representations of an applicant's
experience, not merely collections of factual attributes. Summarizing these
answers into a knowledge base and subsequently regenerating them with an LLM
can lose qualifications, alter tone, and introduce unsupported details.

Aptivi-Laboratoire separates **semantic retrieval from content generation**.
The screening task is formulated as question-to-question information retrieval:
find a compatible reference question and reuse its human-authored answer.
The application agent is responsible for interpreting the employer's question
and assessing compatibility, not synthesizing a new narrative response.

Unlike conventional retrieval-augmented generation (RAG), the retrieved text
is the intended response, not merely context for generative synthesis. The
system employs pretrained semantic representations rather than delegating
retrieval and narrative composition to a generative model.

> **Agents shall employ retrieval-augmented screening with verbatim answer reuse,
> rather than retrieval-augmented text generation.** *(they are not great at it)*
>
>The distinction is important: the LLM should identify the appropriate answer, not compose it.

The design prioritizes factual fidelity, authorial control, reproducibility of
retrieved content, and reduced unnecessary generation. These are design objectives,
not measured improvements in application success or token consumption.

## Corpus Representation

The authoritative corpus is `~/.aptivi/learning/EXPERIENCE_ANSWERS.md`.
It is human-editable and independent of `KNOWLEDGE.md`, which contains factual
knowledge and preferences. See [Persistent Knowledge](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html)
for knowledge authority and human-controlled resolution.

```markdown
# Experience & Technical Screening Answers

## Software Engineering

### Backend development

**Question:** Describe your backend engineering experience.

Your approved first-person answer goes here.
```

The parser recognizes level-two category headings, level-three entry headings,
and exactly one single-line `**Question:**` marker per entry. Each entry contains
an ID, category, title, reference question, and answer. The answer body retains
internal whitespace, paragraph breaks, and punctuation; surrounding line breaks
serve as Markdown delimiters. Duplicate normalized questions, empty entries, and
invalid question markers are rejected. Reference notes outside entries are not
indexed. Avoid level-one to level-three headings inside answer bodies, since
these delimit entries in the current parser.

The retrieval representation is the concatenation

```python
search_text = f'{category}\n{title}\n{question}'
```

Only this text is embedded. The answer is stored separately and returned as
written. This avoids retrieval being dominated by incidental technical terms
in long answers and allows answer-only edits without recomputing vectors.
Information present only in the answer cannot directly influence its dense
ranking.

## Pretrained Neural Representation

The default encoder is [`BAAI/bge-small-en-v1.5`][bge], a pretrained English
text embedding model based on a bidirectional BERT Transformer. Its published
architecture is described in the [model configuration][config].

| Property | Default model |
|---|---|
| Encoder | BERT |
| Transformer layers | 12 |
| Attention heads | 12 |
| Hidden / embedding dimension | 384 |
| Feed-forward intermediate dimension | 1,536 |
| Maximum positional sequence length | 512 tokens |
| Vocabulary size | 30,522 |
| Activation | GELU |
| Sentence representation | CLS-token pooling |
| License | MIT |

### Contrastive Learning and Embedding Space

BGE is trained for semantic embedding retrieval using contrastive learning.
At a high level, such training increases similarity between related texts and
reduces similarity to unrelated examples. Aptivi-Laboratoire does not train
or fine-tune BGE, fit a task-specific classifier, or learn from applicant answers
during search. The encoder weights are pretrained; indexing and retrieval use
inference only.

### Local Inference

[FastEmbed][fastembed] provides the inference interface and executes the ONNX
model locally on CPU. `LocalEmbeddingEncoder` initializes `TextEmbedding` with
one inference thread and the application-specific cache directory. FastEmbed
selects the model artifact for its installed version; the
[Qdrant quantized ONNX distribution][onnx] is one such artifact. Quantized model
weights and the `float32` vectors persisted by Laboratoire are distinct
representations.

```python
model = TextEmbedding(model_name=model_name, cache_dir=str(cache), threads=1)
corpus_vectors = model.passage_embed(search_texts)
query_vector = next(iter(model.query_embed(question)))
```

The query and passage interfaces allow FastEmbed to apply model-specific
retrieval preprocessing. Laboratoire does not inject its own BGE instruction
prefix. Tokenization, model input length handling, and pooling are delegated
to FastEmbed. Long inputs may be truncated by the encoder, so the question
and its material qualifiers should remain concise.

The first dense search may download model artifacts from Hugging Face or
another source configured by FastEmbed. Hugging Face is a distribution service
in this workflow, not a hosted inference provider. Once the required artifacts
are cached, embedding inference does not require an LLM provider, an API key,
or a network request carrying the applicant's text. An anonymous-download
rate-limit warning is not a failure if the model downloads successfully.

### Encoder Interface

`EmbeddingEncoder` defines the structural contract for embedding implementations:

```python
class EmbeddingEncoder(Protocol):
    @property
    def key(self) -> str: ...

    def passages(self, texts: list[str]) -> Iterable[np.ndarray]: ...

    def query(self, text: str) -> np.ndarray: ...
```

`SemanticRetriever` accepts an optional encoder implementing this protocol.
This separates retrieval and cache logic from the concrete inference backend
and allows controlled testing without downloading the default neural model.
The encoder key identifies the embedding representation used by the cache;
it must change when the representation changes incompatibly.

## Mathematical Formulation

Let $q$ denote the live screening question and $d_i$ the search text of entry
$i$. With the model's query and passage preprocessing, respectively:

$$
\mathbf{u}=f_q(q),\qquad \mathbf{v}_i=f_p(d_i),\qquad
\mathbf{u},\mathbf{v}_i\in\mathbb{R}^{d}.
$$

For the default model, $d=384$. Laboratoire converts each vector to little-endian
32-bit floating point, checks that it is finite, nonempty, one-dimensional, and
has a finite nonzero norm, and applies L2 normalization:

$$
\hat{\mathbf{x}}=\frac{\mathbf{x}}{\lVert\mathbf{x}\rVert_2}.
$$

Cosine similarity therefore reduces to the dot product of normalized vectors:

$$
s_i=\frac{\mathbf{u}^{\mathsf T}\mathbf{v}_i}
{\lVert\mathbf{u}\rVert_2\lVert\mathbf{v}_i\rVert_2}
=\hat{\mathbf{u}}^{\mathsf T}\hat{\mathbf{v}}_i.
$$

The implementation uses NumPy dot products and clips numerical excursions to
$[-1,1]$. Search is exhaustive over the corpus, not approximate nearest-neighbor
search. Candidates are ordered by decreasing score, with a stable answer ID
as the tie-breaker. Exact reference-question matches take precedence and receive
score 1.0. Otherwise, only positive scores are returned. The default is three
candidates; the search API permits one to five. Scores are rounded to six
decimal places in the returned candidates after ranking.

Dense similarity computation costs $O(Nd)$ for $N$ entries; sorting costs
$O(N\log N)$, in addition to query inference, parsing, lexical scoring, and SQLite
synchronization. Raw embedding storage is $4Nd$ bytes (about 1.54 MB for 1,000
default-model vectors, excluding SQLite and text overhead). Exact search is
appropriate for a small personal answer bank: a separate vector database or ANN
index would add operational complexity without a demonstrated need.

## Exact Matching and Lexical Fallback

Reference questions are normalized by case-folding and collapsing whitespace.
If an exact match exists, neural inference is bypassed for the entire search;
other candidates are ranked lexically. Empty corpora also require no model.

When neural inference is disabled or fails, lexical ranking uses binary token
sets, with case-folding, a regular-expression tokenizer, and a small stop-word
list. Its score is

$$
s_{\mathrm{lex}}(q,d_i)=\frac{|T(q)\cap T(d_i)|}
{\sqrt{|T(q)|\,|T(d_i)|}},
$$

with zero assigned to empty sets. This is cosine similarity between binary
bag-of-token vectors, not BM25, TF-IDF, or a hybrid dense/lexical score.
The result reports `method` (`cosine` or `lexical`) and `fallback_reason`.
An inference failure is remembered by the retriever instance; subsequent searches
in that instance use lexical ranking until a new instance is created. The
fallback reason reports the exception type rather than applicant text or provider
diagnostics. Exact matches and intentionally disabled dense retrieval need not
have a failure reason.

## Persistent Vector Indexing

The `screening_answers` table in `~/.aptivi/db/memory.db` is a rebuildable
cache, not the source of truth. The schema stores:

| Column | Purpose |
|---|---|
| `answer_id` | SHA-256 of the normalized reference question |
| `category`, `title`, `question`, `answer` | Original entry content |
| `content_hash` | SHA-256 of search text, a null separator, and answer body |
| `embedding_hash` | SHA-256 of the search text |
| `embedding_model` | FastEmbed version, model name, and implementation key (default encoder) |
| `embedding` | Normalized little-endian `float32` vector as a BLOB |

On each search the Markdown is read and parsed. Cached embeddings are selected
by model key and search-text hash; vectors are checked against the query dimension.
Only missing or invalid vectors are recomputed during dense retrieval. A change
to the category, title, or reference question changes the search-text hash; an
answer-only edit updates the content without requiring a new vector. Changing
the model name or FastEmbed version changes the cache key. The key does not pin
a remote weight revision, so strict reproducibility across fresh model downloads
is not guaranteed.

Inference runs outside the database write transaction. Synchronization uses
`BEGIN IMMEDIATE`, checks the source snapshot, deletes entries no longer present,
and upserts current entries. The source is checked again after synchronization;
a concurrent source change triggers a retry, with failure after two attempts.
Multiple workers may redundantly compute the same missing embeddings; the design
avoids holding a database write lock during model inference rather than enforcing
single-flight embedding computation.

Lexical searches and exact matches synchronize corpus content without requiring
new embeddings. Existing vectors are retained when their search-text hash is
unchanged; a changed search-text hash invalidates the corresponding cached
representation unless a replacement vector is supplied.

```mermaid
flowchart TD
    Q[Live question] --> Parse[Read and parse authoritative Markdown]
    Parse --> Exact{Exact match?}
    Exact -- Yes --> Lexical[Lexical ranking and exact-match priority]
    Exact -- No --> Dense{Dense inference available?}
    Dense -- No --> Lexical
    Dense -- Yes --> Query[Encode query]
    Query --> Cache[Load cached passage vectors]
    Cache --> Missing[Encode missing or invalid vectors]
    Missing --> Similarity[Exact cosine ranking]
    Query -. Inference failure .-> Lexical
    Missing -. Inference failure .-> Lexical
    Lexical --> Sync[Transactional corpus synchronization]
    Similarity --> Sync
    Sync --> Check{Source unchanged?}
    Check -- Yes --> Result[Return ranked candidates]
    Check -- No --> Retry[Retry within bounded attempt count]
    Retry --> Parse
```

## Agent Integration

Both Claude and Codex application agents receive the read-only
`screening/search_screening_answers` MCP tool. The tool accepts a question
(up to 4,000 characters) and a candidate limit. It returns structured entries,
similarity scores, exact-match indicators, and retrieval diagnostics. It can
update the derived SQLite cache, but does not edit the source Markdown or
browser. Errors handled by the MCP wrapper return an unavailable status and
an empty candidate list rather than fabricated results.

The application prompt requires retrieval for unanswered mandatory open-ended
questions. A candidate may be used only when it satisfies the question's scope,
qualifiers, required answer type, current applicant facts, and field constraints.
The agent is instructed to copy the selected answer exactly and confirm the
entered value, without paraphrasing, combining, tailoring, or truncating it.
If no compatible answer is available, a blocking mandatory question becomes a
human-resolution issue; unmatched optional narrative fields are left blank.
Numeric and factual questions continue to use confirmed applicant knowledge.
Retrieval does not authorize consent or disclosure beyond the applicant's choices.

Local embedding inference is independent of the configured LLM, but the
application agent still sees the retrieved candidates. Candidate selection and
browser field entry are agent-mediated. Verbatim entry is a prompt-level policy,
not a deterministic browser-fill guarantee. The bank is therefore not a complete
replacement for reviewing sensitive or consequential application responses.

## Configuration and Usage

Install the optional dependency using `uv sync --all-extras`, or include
`--extra screening` with the extras required by your setup. For a pip installation,
include the `screening` extra alongside other selected extras. See the root
[README](https://mirabelleding.github.io/Aptivi-Laboratoire/) for installation instructions. The model cache is
`~/.aptivi/screening-models/` (relative to the configured application root).

In `~/.aptivi/settings/.env`:

```dotenv
APTIVI_SCREENING_MODEL=BAAI/bge-small-en-v1.5
APTIVI_SCREENING_EMBEDDINGS=auto
```

Set `APTIVI_SCREENING_EMBEDDINGS=lexical` to disable neural inference for
the screening MCP server. Direct Python callers can set `use_embeddings=False`.
The model may be replaced with another supported FastEmbed text encoder; the
dimension and cache storage follow that model.

```python
from aptivi.runtime import config
from aptivi.domain.knowledge.retrieval.embedding import (
    SemanticRetriever,
)

retriever = SemanticRetriever(config.APP_DIR)
result = retriever.search('Describe your experience building reliable AI systems.')
print(result['method'], result['fallback_reason'])
for candidate in result['candidates']:
    print(candidate['similarity'], candidate['question'])
    print(candidate['answer'])
```

## Retrieval Evaluation Methodology

Cosine similarity is not a calibrated probability of answer suitability. A
question about a specific platform or professional experience can rank highly
against a semantically related but materially incompatible answer. BGE's
[model card][bge] also cautions against treating absolute score magnitudes as
universal relevance thresholds. No fixed semantic acceptance threshold is
implemented; the positive-score filter is not a compatibility classifier.

An evaluation corpus could label query/reference pairs by relevance and
separately label whether the answer is fully compatible. Useful metrics include
recall@k, precision@k, mean reciprocal rank, and nDCG@k, plus false acceptance and
rejection rates at the answer-selection stage. Tests should include paraphrases,
hard negatives, quantitative requirements, temporal qualifiers, and out-of-domain
questions. Verbatim field-entry fidelity should be measured separately. Lexical
retrieval provides a baseline for quantifying the benefit of dense embeddings.
These are proposed evaluation methods, not reported benchmark results.

## Implementation Reference

Paths are relative to `aptivi/`.

| Module | Responsibility |
|---|---|
| `memory/retrieval/corpus.py` | Markdown parsing, corpus identity, and exact answer persistence |
| `memory/retrieval/encoder.py` | Encoder interface, local inference, and normalization |
| `memory/retrieval/retriever.py` | Exact, lexical, and dense retrieval, ranking, and index synchronization |
| `memory/retrieval/vector_index.py` | SQLite vector cache and transactional synchronization |
| `integrations/screening_mcp.py` | Read-only answer retrieval interface |
| `agents/mcp.py` | Claude and Codex tool configuration |
| `execution/prompt/policies.py` | Compatibility and verbatim-reuse policy |
| `memory/knowledge.py` | Human-confirmed answer persistence |
| `cli/resolve.py` | Interactive issue grouping and confirmation |

[bge]: https://huggingface.co/BAAI/bge-small-en-v1.5
[config]: https://huggingface.co/BAAI/bge-small-en-v1.5/blob/main/config.json
[onnx]: https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q
[fastembed]: https://github.com/qdrant/fastembed
