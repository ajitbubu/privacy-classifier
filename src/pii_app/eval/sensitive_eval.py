"""Special-category detection measured on linked and unlinked sentences (gap T86).

    .venv/bin/python -m pii_app.eval.sensitive_eval              # rules (keyword detector)
    .venv/bin/python -m pii_app.eval.sensitive_eval --provider   # rules and the configured model

data/gold/sensitive (eval/build_corpus.py) holds, per category, sentences that name a person with
the category's term (in gold) and sentences that mention the topic with no person (not in gold).
A finding on an unlinked sentence is a false positive, so precision here says how often a finding
is about a person. Report only: no gate, nothing written. Counts only: no text or value printed.
"""

import argparse
import sys

from pii_app.eval.evaluate import evaluate, model_pipeline

CORPUS, GOLD = "gold/sensitive/corpus", "gold/sensitive/gold.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", action="store_true",
                        help="add the configured model (PII_NER_PROVIDER) to the rules")
    args = parser.parse_args(argv)
    pipeline = model_pipeline("--provider needs a configured model") if args.provider else None
    result = evaluate(pipeline, corpus=CORPUS, gold_file=GOLD)
    print(f"{'entity':32} {'prec':>5} {'recall':>6} {'tp':>4} {'fp':>4} {'fn':>4}")
    for entity, row in sorted(result["metrics"].items()):
        print(f"{entity:32} {row['precision']:5.2f} {row['recall']:6.2f} "
              f"{row['tp']:4d} {row['fp']:4d} {row['fn']:4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
