# Execution Telemetry

Run-level execution and token-usage statistics grouped by `model`, `git_version` and `workers`, with aggregates by model and worker count.

## Execution

| LLM model | Git revision | Workers | Runs | Attempts | Applied | Applied (%) | Duration (hh:mm:ss) | min/attempt | Applied/h |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gpt-6-luna` | `5975186e3880` | 1 | 2 | 10 | 1 | 10.00 | 00:11:31 | 1.15 | 5.21 |
| `gpt-6-luna` | `d634f0edacbb` | 1 | 2 | 87 | 41 | 47.13 | 03:39:36 | 2.52 | 11.20 |
| `gpt-6-luna` | `ac59dea21f08` | 1 | 2 | 15 | 4 | 26.67 | 00:39:46 | 2.65 | 6.04 |
| `gpt-6-luna` | `9f790b96a1b3` | 1 | 2 | 2 | 0 | 0.00 | 00:03:58 | 1.98 | 0.00 |
| `gpt-6-luna` | `9f790b96a1b3-dirty` | 1 | 1 | 25 | 6 | 24.00 | 01:04:05 | 2.56 | 5.62 |
| `gpt-6-luna` | `e64fa0f697aa` | 1 | 1 | 176 | 62 | 35.23 | 12:35:14 | 4.29 | 4.93 |
| `gpt-6-luna` | `4a4a30bcadbb-dirty` | 1 | 5 | 6 | 0 | 0.00 | 00:01:00 | 0.17 | 0.00 |
| **`gpt-6-luna`** | **Total** | **1** | **15** | **321** | **114** | **35.51** | **18:15:10** | **3.41** | **6.25** |

## Token usage

| LLM model | Git revision | Workers | Records | Input | Cached input | Uncached input | Output | Reasoning | Cache hit (%) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gpt-6-luna` | `5975186e3880` | 1 | 5 | 4,129,833 | 3,814,400 | 315,433 | 9,012 | 3,627 | 92.36 |
| `gpt-6-luna` | `d634f0edacbb` | 1 | 84 | 192,511,288 | 185,824,896 | 6,686,392 | 276,377 | 125,162 | 96.53 |
| `gpt-6-luna` | `ac59dea21f08` | 1 | 10 | 15,661,896 | 15,033,728 | 628,168 | 25,899 | 11,383 | 95.99 |
| `gpt-6-luna` | `9f790b96a1b3` | 1 | 0 | — | — | — | — | — | — |
| `gpt-6-luna` | `9f790b96a1b3-dirty` | 1 | 23 | 61,752,110 | 59,643,776 | 2,108,334 | 76,404 | 32,840 | 96.59 |
| `gpt-6-luna` | `e64fa0f697aa` | 1 | 167 | 315,048,464 | 302,000,256 | 13,048,208 | 462,250 | 203,547 | 95.86 |
| `gpt-6-luna` | `4a4a30bcadbb-dirty` | 1 | 0 | — | — | — | — | — | — |
| **`gpt-6-luna`** | **Total** | **1** | **289** | **589,103,591** | **566,317,056** | **22,786,535** | **849,942** | **376,559** | **96.13** |

## Mean token usage per complete record

| LLM model | Git revision | Workers | Input | Cached input | Uncached input | Output | Reasoning |
|---|---|---:|---:|---:|---:|---:|---:|
| `gpt-6-luna` | `5975186e3880` | 1 | 825,967 | 762,880 | 63,087 | 1,802 | 725 |
| `gpt-6-luna` | `d634f0edacbb` | 1 | 2,291,801 | 2,212,201 | 79,600 | 3,290 | 1,490 |
| `gpt-6-luna` | `ac59dea21f08` | 1 | 1,566,190 | 1,503,373 | 62,817 | 2,590 | 1,138 |
| `gpt-6-luna` | `9f790b96a1b3` | 1 | — | — | — | — | — |
| `gpt-6-luna` | `9f790b96a1b3-dirty` | 1 | 2,684,874 | 2,593,208 | 91,667 | 3,322 | 1,428 |
| `gpt-6-luna` | `e64fa0f697aa` | 1 | 1,886,518 | 1,808,385 | 78,133 | 2,768 | 1,219 |
| `gpt-6-luna` | `4a4a30bcadbb-dirty` | 1 | — | — | — | — | — |
| **`gpt-6-luna`** | **Total** | **1** | **2,038,421** | **1,959,575** | **78,846** | **2,941** | **1,303** |

## Aggregation notes

- All runs are included, including CLI dashboard development tests. Clean and dirty revisions are grouped separately; dirty identifiers do not uniquely identify working-tree contents.
- Duration is cumulative elapsed run time. Applied rate and throughput use aggregate attempt counts and durations. With multiple workers, `min/attempt` measures elapsed time per processed attempt, not mean individual attempt latency; `Applied/h` measures total run throughput.
- Token totals include recorded usage only. Dashes denote unavailable measurements, not zero consumption. Cost was not recorded.
- Cache hit rates are computed as total cached input divided by total input; token means use complete usage-record counts, not attempt counts. Ratios and means are recomputed from totals within each group.