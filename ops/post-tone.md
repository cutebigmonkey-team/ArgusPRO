# Local estimate of general post tone

The estimate concerns the language of the post. A negative description of a fire
provides no evidence that the author criticizes DSNS. Only verified TypeSafe results
drive the DSNS charts, criticism, complaint, risk and evidence sections.
The local model uses the title and text in the browser. It has no network requests,
training on archive data, persistent cache or access to comments. Repeated use of
the same unchanged archive row reuses its result in memory.

## Source and rebuild

Derived from [COSMUS](https://huggingface.co/datasets/YShynkarov/COSMUS/tree/2dceb004aa758e56a4d073d9122f8adbd9f3db3c)
by Yurii Shynkarov, Veronika Solopova and Vera Schmitt, [UNLP 2025](https://aclanthology.org/2025.unlp-1.18/).
The dataset card lists MIT and the paper specifies [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
This adaptation includes only numeric feature hashes and quantized weights.
No training documents, user names or document IDs are distributed.

Use the original `COSMUS dataset.parquet` at that revision. The script checks its
SHA-256 digest. The reference environment used Python 3.12, DuckDB 2.0.1,
NumPy 2.3.5, scikit-learn 1.8.0, Node 24 and one OpenBLAS thread.

```sh
OPENBLAS_NUM_THREADS=1 python ops/train_post_tone.py 'COSMUS dataset.parquet'
```

The training split supplies 9,289 distinct, non-mixed examples after removing
exact matches to held-out documents. Logistic regression uses binary TF-IDF
over words, prefixes, suffixes and punctuation in the first 1,024 characters.
The runtime uses unsigned 32-bit FNV-1a hashes and 8-bit weights.
The decision threshold of 0.75 was chosen on the validation split to prioritize
precision over coverage. The softmax score is not calibrated. Fewer than three
Cyrillic words, insufficient vocabulary or a score below threshold leave a post
unclassified. Short headlines, sarcasm, mixed sentiment, other languages, and
long posts with a change of tone may be misclassified.

## Evaluation

The exported JavaScript classifier was evaluated on the entire official test split.
Mixed gold labels count as errors if the classifier chooses one of the three tones.

| Language | Documents | Classified | Correct among classified |
| --- | ---: | ---: | ---: |
| All | 1,223 | 521 | 426 |
| Ukrainian | 803 | 342 | 282 |
| Russian | 357 | 140 | 111 |
| Code-switched | 63 | 39 | 33 |

Coverage was 42.6%. Accuracy among classified documents was 81.8%.
These results describe COSMUS. Accuracy on the ARGUS news archive is unknown.
